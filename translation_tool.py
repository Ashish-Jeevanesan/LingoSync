import concurrent.futures
import json
import logging
import os
import re
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, scrolledtext, ttk

try:
    import google.generativeai as genai
except ImportError as exc:
    raise SystemExit("pip install google-generativeai") from exc


DEFAULT_BATCH_SIZE = 20
DEFAULT_TIMEOUT_SECONDS = 20
DEFAULT_MAX_RETRIES = 3
DEFAULT_BACKOFF_SECONDS = (2, 4, 6)
SUPPORTED_EXTENSIONS = (".properties", ".xml", ".js")
LOCALIZED_FILE_PATTERN = re.compile(r"_[a-z]{2}(?:_[A-Z]{2})?\.")
NUMBERED_LINE_PATTERN = re.compile(r"^\s*\[(\d+)\]\s?(.*)$")
JS_ASSIGNMENT_PATTERN = re.compile(r'(?P<prefix>=\s*["\'])(?P<text>.*?)(?P<suffix>["\'])')


@dataclass(frozen=True)
class TranslationSettings:
    batch_size: int = DEFAULT_BATCH_SIZE
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_retries: int = DEFAULT_MAX_RETRIES
    backoff_seconds: tuple[int, ...] = DEFAULT_BACKOFF_SECONDS


class StateManager:
    def __init__(self, path: str = "translation_state.json"):
        self.path = Path(path)
        self.state = {"processed_files": []}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            processed = data.get("processed_files", [])
            self.state["processed_files"] = [self.normalize_path(item) for item in processed]
        except (OSError, json.JSONDecodeError):
            self.state = {"processed_files": []}

    def save(self) -> None:
        temp_path = self.path.with_suffix(f"{self.path.suffix}.tmp")
        with temp_path.open("w", encoding="utf-8") as handle:
            json.dump(self.state, handle, indent=2)
        os.replace(temp_path, self.path)

    @staticmethod
    def normalize_path(file_path: str) -> str:
        return os.path.normcase(os.path.normpath(file_path))

    def is_processed(self, file_path: str) -> bool:
        normalized = self.normalize_path(file_path)
        return normalized in self.state["processed_files"]

    def mark_processed(self, file_path: str) -> None:
        normalized = self.normalize_path(file_path)
        if normalized not in self.state["processed_files"]:
            self.state["processed_files"].append(normalized)
            self.save()


class TextHandler(logging.Handler):
    def __init__(self, app: "TranslationTool"):
        super().__init__()
        self.app = app

    def emit(self, record: logging.LogRecord) -> None:
        message = self.format(record)
        self.app.after(0, lambda: self.app.append_log(message))


class GeminiBatchTranslator:
    def __init__(
        self,
        model_factory,
        target_language: str,
        logger: logging.Logger,
        stop_event: threading.Event,
        settings: TranslationSettings,
    ):
        self.model_factory = model_factory
        self.target_language = target_language
        self.logger = logger
        self.stop_event = stop_event
        self.settings = settings

    def translate_batch(self, texts: list[str]) -> list[str]:
        if not texts:
            return []

        results: list[str] = []
        for start_index in range(0, len(texts), self.settings.batch_size):
            if self.stop_event.is_set():
                self.logger.warning("Stop requested. Remaining translation batches are skipped.")
                results.extend(texts[start_index:])
                break

            chunk = texts[start_index:start_index + self.settings.batch_size]
            translated_chunk = self._translate_chunk(chunk, start_index // self.settings.batch_size + 1)
            results.extend(translated_chunk)

        return results

    def _translate_chunk(self, chunk: list[str], batch_number: int) -> list[str]:
        prompt = self.build_prompt(chunk)
        self.logger.info("Batch %s input (%s lines): %s", batch_number, len(chunk), chunk)

        for attempt in range(1, self.settings.max_retries + 1):
            if self.stop_event.is_set():
                self.logger.warning("Stop requested before batch %s attempt %s.", batch_number, attempt)
                return chunk[:]

            try:
                raw_text = self.call_model_with_timeout(prompt, batch_number, attempt)
                self.logger.info("Batch %s raw API response: %r", batch_number, raw_text)

                if raw_text is None or not raw_text.strip():
                    raise ValueError("Empty response")

                parsed = self.parse_numbered_output(raw_text, len(chunk))
                cleaned = self.clean_translations(parsed, chunk)
                self.logger.info("Batch %s cleaned output: %s", batch_number, cleaned)
                self.logger.info("Batch %s final decision: using translated chunk.", batch_number)
                return cleaned
            except TimeoutError as exc:
                self.logger.error("Batch %s timeout on attempt %s: %s", batch_number, attempt, exc)
            except ValueError as exc:
                self.logger.error("Batch %s validation error on attempt %s: %s", batch_number, attempt, exc)
            except Exception as exc:
                self.logger.error("Batch %s unexpected error on attempt %s: %s", batch_number, attempt, exc)

            if attempt < self.settings.max_retries:
                backoff = self.settings.backoff_seconds[min(attempt - 1, len(self.settings.backoff_seconds) - 1)]
                self.logger.info("Batch %s retrying after %s seconds.", batch_number, backoff)
                time.sleep(backoff)

        fallback = self.clean_translations(chunk[:], chunk)
        self.logger.warning("Batch %s final decision: using fallback chunk.", batch_number)
        self.logger.info("Batch %s fallback output: %s", batch_number, fallback)
        return fallback

    def build_prompt(self, texts: list[str]) -> str:
        numbered_input = "\n".join(f"[{index}] {text}" for index, text in enumerate(texts, start=1))
        line_count = len(texts)
        return (
            f"Translate the following UI text into {self.target_language}.\n\n"
            f"Rules:\n"
            f"1. Return EXACTLY {line_count} lines.\n"
            f"2. Use the exact same numbering format: [number] translation.\n"
            f"3. Do not skip, merge, reorder, or add lines.\n"
            f"4. Preserve placeholders and markup exactly, including values like {{0}}, {{1}}, <b>, </b>, %s, and HTML/XML tags.\n"
            f"5. Always translate UI words such as Print, Total, Save, Cancel, and Delete.\n"
            f"6. If the source text is blank, still return the numbered line with no extra commentary.\n"
            f"7. Do not explain anything.\n\n"
            f"Input:\n{numbered_input}"
        )

    def call_model_with_timeout(self, prompt: str, batch_number: int, attempt: int) -> str:
        model = self.model_factory()
        self.logger.info(
            "Batch %s calling model %s (attempt %s, timeout=%ss).",
            batch_number,
            getattr(model, "model_name", "unknown"),
            attempt,
            self.settings.timeout_seconds,
        )
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = executor.submit(model.generate_content, prompt)
        try:
            try:
                response = future.result(timeout=self.settings.timeout_seconds)
            except concurrent.futures.TimeoutError as exc:
                future.cancel()
                raise TimeoutError("API call timed out") from exc
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        response_text = getattr(response, "text", None)
        if response_text is None and hasattr(response, "candidates"):
            parts: list[str] = []
            for candidate in getattr(response, "candidates", []):
                content = getattr(candidate, "content", None)
                for part in getattr(content, "parts", []) or []:
                    if hasattr(part, "text"):
                        parts.append(part.text)
            response_text = "\n".join(parts)
        return response_text or ""

    def parse_numbered_output(self, raw_text: str, expected_count: int) -> list[str]:
        lines = raw_text.splitlines()
        if len(lines) != expected_count:
            raise ValueError(f"Count mismatch: expected {expected_count}, got {len(lines)}")

        parsed: list[str] = []
        for expected_index, line in enumerate(lines, start=1):
            match = NUMBERED_LINE_PATTERN.match(line)
            if not match:
                raise ValueError(f"Line {expected_index} missing expected numbering: {line!r}")

            actual_index = int(match.group(1))
            if actual_index != expected_index:
                raise ValueError(
                    f"Line ordering mismatch: expected index {expected_index}, got {actual_index}"
                )

            parsed.append(match.group(2))

        return parsed

    def clean_translations(self, parsed_lines: list[str], originals: list[str]) -> list[str]:
        cleaned: list[str] = []
        for index, (translated, original) in enumerate(zip(parsed_lines, originals), start=1):
            normalized = translated.rstrip("\r")
            if normalized == "":
                self.logger.warning("Batch line %s empty after parsing. Using original text.", index)
                cleaned.append(original)
            else:
                cleaned.append(normalized)
        return cleaned


class TranslationTool(tk.Tk):
    def __init__(self):
        super().__init__()

        self.title("Localization Translator")
        self.geometry("900x750")
        self.minsize(900, 750)

        self.source_dir = tk.StringVar()
        self.dest_dir = tk.StringVar()
        self.target_lang_code = tk.StringVar(value="es")
        self.target_suffix = tk.StringVar(value="_es_ES")
        self.batch_size = tk.IntVar(value=DEFAULT_BATCH_SIZE)
        self.timeout_seconds = tk.IntVar(value=DEFAULT_TIMEOUT_SECONDS)
        self.max_retries = tk.IntVar(value=DEFAULT_MAX_RETRIES)
        self.save_in_place = tk.BooleanVar(value=False)

        self.gemini_api_key = tk.StringVar()
        self.gemini_model = tk.StringVar(value="gemini-1.5-flash")
        self.api_status = tk.StringVar(value="Not Connected")
        self.current_file_status = tk.StringVar(value="Idle")
        self.progress_status = tk.StringVar(value="0/0 files")
        self.progress_value = tk.DoubleVar(value=0.0)

        self.stop_event = threading.Event()
        self.worker_thread: threading.Thread | None = None
        self.state_manager = StateManager()

        self._configure_styles()
        self.setup_logging()
        self.setup_ui()
        self.toggle_dest()

    def _configure_styles(self) -> None:
        default_font = tkfont.nametofont("TkDefaultFont")
        default_font.configure(size=10)
        heading_font = tkfont.nametofont("TkHeadingFont")
        heading_font.configure(size=11, weight="bold")

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TLabelframe", padding=10)
        style.configure("TLabelframe.Label", font=heading_font)
        style.configure("TButton", padding=(10, 6))
        style.configure("TLabel", padding=(0, 2))
        style.configure("Status.TLabel", font=default_font)

    def setup_logging(self) -> None:
        self.logger = logging.getLogger("translation_tool")
        self.logger.setLevel(logging.INFO)
        self.logger.handlers.clear()
        self.logger.propagate = False

        formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s", "%Y-%m-%d %H:%M:%S")

        file_handler = logging.FileHandler("translator.log", mode="w", encoding="utf-8")
        file_handler.setFormatter(formatter)
        self.logger.addHandler(file_handler)

        gui_handler = TextHandler(self)
        gui_handler.setFormatter(formatter)
        self.logger.addHandler(gui_handler)

    def setup_ui(self) -> None:
        root = ttk.Frame(self, padding=12)
        root.grid(row=0, column=0, sticky="nsew")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        for column in range(4):
            root.grid_columnconfigure(column, weight=1 if column == 1 else 0)
        root.grid_rowconfigure(4, weight=1)

        file_frame = ttk.LabelFrame(root, text="File Configuration")
        file_frame.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 10))
        file_frame.grid_columnconfigure(1, weight=1)

        ttk.Label(file_frame, text="Source Directory").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=5)
        ttk.Entry(file_frame, textvariable=self.source_dir, width=80).grid(row=0, column=1, sticky="ew", pady=5)
        ttk.Button(file_frame, text="Browse", command=lambda: self.browse(self.source_dir)).grid(row=0, column=2, padx=(10, 0), pady=5)

        ttk.Label(file_frame, text="Destination Directory").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=5)
        self.dest_entry = ttk.Entry(file_frame, textvariable=self.dest_dir, width=80)
        self.dest_entry.grid(row=1, column=1, sticky="ew", pady=5)
        self.dest_button = ttk.Button(file_frame, text="Browse", command=lambda: self.browse(self.dest_dir))
        self.dest_button.grid(row=1, column=2, padx=(10, 0), pady=5)

        ttk.Checkbutton(
            file_frame,
            text="Save translated files next to source files",
            variable=self.save_in_place,
            command=self.toggle_dest,
        ).grid(row=2, column=1, sticky="w", pady=(5, 0))

        api_frame = ttk.LabelFrame(root, text="API Settings")
        api_frame.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(0, 10))
        api_frame.grid_columnconfigure(1, weight=1)

        ttk.Label(api_frame, text="API Key").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=5)
        ttk.Entry(api_frame, textvariable=self.gemini_api_key, show="*", width=80).grid(row=0, column=1, sticky="ew", pady=5)
        ttk.Button(api_frame, text="Connect", command=self.init_api).grid(row=0, column=2, padx=(10, 0), pady=5)

        ttk.Label(api_frame, text="API Status").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=5)
        ttk.Label(api_frame, textvariable=self.api_status, style="Status.TLabel").grid(row=1, column=1, sticky="w", pady=5)

        ttk.Label(api_frame, text="Model").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=5)
        self.model_combo = ttk.Combobox(api_frame, textvariable=self.gemini_model, state="readonly", width=50)
        self.model_combo.grid(row=2, column=1, sticky="w", pady=5)
        self.model_combo["values"] = (self.gemini_model.get(),)

        translation_frame = ttk.LabelFrame(root, text="Translation Settings")
        translation_frame.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(0, 10))
        for column in range(7):
            translation_frame.grid_columnconfigure(column, weight=1 if column % 2 == 1 else 0)

        ttk.Label(translation_frame, text="Target Language").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=5)
        ttk.Entry(translation_frame, textvariable=self.target_lang_code, width=15).grid(row=0, column=1, sticky="w", pady=5)

        ttk.Label(translation_frame, text="Suffix").grid(row=0, column=2, sticky="w", padx=(20, 10), pady=5)
        ttk.Entry(translation_frame, textvariable=self.target_suffix, width=15).grid(row=0, column=3, sticky="w", pady=5)

        ttk.Label(translation_frame, text="Batch Size").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=5)
        ttk.Spinbox(translation_frame, from_=1, to=100, textvariable=self.batch_size, width=10).grid(row=1, column=1, sticky="w", pady=5)

        ttk.Label(translation_frame, text="Timeout (sec)").grid(row=1, column=2, sticky="w", padx=(20, 10), pady=5)
        ttk.Spinbox(translation_frame, from_=5, to=120, textvariable=self.timeout_seconds, width=10).grid(row=1, column=3, sticky="w", pady=5)

        ttk.Label(translation_frame, text="Retries").grid(row=1, column=4, sticky="w", padx=(20, 10), pady=5)
        ttk.Spinbox(translation_frame, from_=1, to=10, textvariable=self.max_retries, width=10).grid(row=1, column=5, sticky="w", pady=5)

        execution_frame = ttk.LabelFrame(root, text="Execution")
        execution_frame.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(0, 10))
        execution_frame.grid_columnconfigure(1, weight=1)

        self.start_button = ttk.Button(execution_frame, text="Start", command=self.start_thread)
        self.start_button.grid(row=0, column=0, padx=(0, 10), pady=5)

        self.stop_button = ttk.Button(execution_frame, text="Stop", command=self.stop_processing, state=tk.DISABLED)
        self.stop_button.grid(row=0, column=1, sticky="w", pady=5)

        ttk.Label(execution_frame, text="Current File").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=5)
        ttk.Label(execution_frame, textvariable=self.current_file_status).grid(row=1, column=1, sticky="w", pady=5)

        ttk.Label(execution_frame, text="Progress").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=5)
        ttk.Label(execution_frame, textvariable=self.progress_status).grid(row=2, column=1, sticky="w", pady=5)

        self.progress_bar = ttk.Progressbar(execution_frame, variable=self.progress_value, maximum=100, mode="determinate")
        self.progress_bar.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(5, 0))

        logs_frame = ttk.LabelFrame(root, text="Logs")
        logs_frame.grid(row=4, column=0, columnspan=4, sticky="nsew")
        logs_frame.grid_rowconfigure(0, weight=1)
        logs_frame.grid_columnconfigure(0, weight=1)

        self.log_widget = scrolledtext.ScrolledText(logs_frame, wrap=tk.WORD, font=("Consolas", 10))
        self.log_widget.grid(row=0, column=0, sticky="nsew")
        self.log_widget.configure(state=tk.DISABLED)

    def browse(self, variable: tk.StringVar) -> None:
        selected = filedialog.askdirectory()
        if selected:
            variable.set(selected)

    def toggle_dest(self) -> None:
        state = tk.DISABLED if self.save_in_place.get() else tk.NORMAL
        self.dest_entry.configure(state=state)
        self.dest_button.configure(state=state)

    def append_log(self, message: str) -> None:
        self.log_widget.configure(state=tk.NORMAL)
        self.log_widget.insert(tk.END, message + "\n")
        self.log_widget.see(tk.END)
        self.log_widget.configure(state=tk.DISABLED)

    def set_running_state(self, running: bool) -> None:
        self.start_button.configure(state=tk.DISABLED if running else tk.NORMAL)
        self.stop_button.configure(state=tk.NORMAL if running else tk.DISABLED)

    def set_status_var(self, variable: tk.StringVar, value: str) -> None:
        self.after(0, lambda: variable.set(value))

    def update_progress(self, processed: int, total: int) -> None:
        percentage = 0.0 if total == 0 else (processed / total) * 100
        self.after(
            0,
            lambda: (
                self.progress_status.set(f"{processed}/{total} files"),
                self.progress_value.set(percentage),
            ),
        )

    def init_api(self) -> None:
        api_key = self.gemini_api_key.get().strip()
        if not api_key:
            self.api_status.set("Failed: API key required")
            self.logger.error("API initialization failed: missing API key.")
            return

        try:
            genai.configure(api_key=api_key)
            models = self.populate_models()
            if not models:
                raise RuntimeError("No supported generateContent models found.")

            model = self.get_model()
            response = model.generate_content("Reply with OK.")
            preview = getattr(response, "text", "").strip()
            self.api_status.set("Connected")
            self.logger.info("API initialized successfully. Test response: %s", preview or "<empty>")
        except Exception as exc:
            self.api_status.set("Failed")
            self.logger.error("API initialization failed: %s", exc)

    def populate_models(self) -> list[str]:
        models: list[str] = []
        for model in genai.list_models():
            methods = getattr(model, "supported_generation_methods", []) or []
            if "generateContent" not in methods:
                continue

            name = getattr(model, "name", "").replace("models/", "")
            if name:
                models.append(name)

        models = sorted(set(models))
        if models:
            self.model_combo["values"] = models
            if self.gemini_model.get() not in models:
                self.gemini_model.set(models[0])
        return models

    def get_model(self):
        return genai.GenerativeModel(self.gemini_model.get())

    def validate_inputs(self) -> bool:
        source_dir = self.source_dir.get().strip()
        destination_dir = self.dest_dir.get().strip()
        suffix = self.target_suffix.get().strip()
        language = self.target_lang_code.get().strip()
        api_key = self.gemini_api_key.get().strip()

        if not api_key:
            self.logger.error("Validation failed: API key is required.")
            return False
        if not source_dir or not os.path.isdir(source_dir):
            self.logger.error("Validation failed: source directory does not exist.")
            return False
        if not self.save_in_place.get() and not destination_dir:
            self.logger.error("Validation failed: destination directory is required unless save-in-place is enabled.")
            return False
        if not suffix.startswith("_"):
            self.logger.error("Validation failed: suffix must start with '_'.")
            return False
        if not language:
            self.logger.error("Validation failed: target language is required.")
            return False
        if self.batch_size.get() <= 0:
            self.logger.error("Validation failed: batch size must be greater than zero.")
            return False
        if self.timeout_seconds.get() <= 0:
            self.logger.error("Validation failed: timeout must be greater than zero.")
            return False
        if self.max_retries.get() <= 0:
            self.logger.error("Validation failed: retries must be greater than zero.")
            return False
        return True

    def start_thread(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            self.logger.warning("Translation is already running.")
            return

        if not self.validate_inputs():
            return

        self.stop_event.clear()
        self.set_running_state(True)
        self.set_status_var(self.current_file_status, "Preparing")
        self.update_progress(0, 0)
        self.worker_thread = threading.Thread(target=self.run, daemon=True)
        self.worker_thread.start()

    def stop_processing(self) -> None:
        self.stop_event.set()
        self.logger.warning("Stop requested by user.")
        self.set_status_var(self.current_file_status, "Stopping")

    def get_translation_settings(self) -> TranslationSettings:
        return TranslationSettings(
            batch_size=self.batch_size.get(),
            timeout_seconds=self.timeout_seconds.get(),
            max_retries=self.max_retries.get(),
            backoff_seconds=DEFAULT_BACKOFF_SECONDS,
        )

    def run(self) -> None:
        try:
            genai.configure(api_key=self.gemini_api_key.get().strip())
            files_to_process = self.collect_source_files(self.source_dir.get().strip())
            total_files = len(files_to_process)
            self.logger.info("Discovered %s eligible base files.", total_files)
            self.update_progress(0, total_files)

            translator = GeminiBatchTranslator(
                model_factory=self.get_model,
                target_language=self.target_lang_code.get().strip(),
                logger=self.logger,
                stop_event=self.stop_event,
                settings=self.get_translation_settings(),
            )

            processed_count = 0
            for file_path in files_to_process:
                if self.stop_event.is_set():
                    self.logger.warning("Processing stopped before file completion.")
                    break

                self.set_status_var(self.current_file_status, file_path)
                try:
                    self.process_file(file_path, translator)
                    self.state_manager.mark_processed(file_path)
                except Exception as exc:
                    self.logger.error("FAILED %s: %s", file_path, exc)
                finally:
                    processed_count += 1
                    self.update_progress(processed_count, total_files)

            if self.stop_event.is_set():
                self.set_status_var(self.current_file_status, "Stopped")
            else:
                self.set_status_var(self.current_file_status, "Completed")
                self.logger.info("Processing complete.")
        except Exception as exc:
            self.set_status_var(self.current_file_status, "Failed")
            self.logger.error("Run failed: %s", exc)
        finally:
            self.after(0, lambda: self.set_running_state(False))

    def collect_source_files(self, source_root: str) -> list[str]:
        eligible_files: list[str] = []
        for dir_path, _, files in os.walk(source_root):
            for file_name in files:
                if not file_name.endswith(SUPPORTED_EXTENSIONS):
                    continue
                if LOCALIZED_FILE_PATTERN.search(file_name):
                    self.logger.info("Skipping localized file: %s", file_name)
                    continue

                full_path = os.path.join(dir_path, file_name)
                if self.state_manager.is_processed(full_path):
                    self.logger.info("Skipping already processed file: %s", full_path)
                    continue

                eligible_files.append(full_path)
        return eligible_files

    def process_file(self, source_file: str, translator: GeminiBatchTranslator) -> None:
        with open(source_file, "r", encoding="utf-8", errors="ignore") as handle:
            content = handle.read()

        translated_content = self.translate_content(content, source_file, translator)
        destination_file = self.build_destination_path(source_file)
        os.makedirs(os.path.dirname(destination_file), exist_ok=True)
        self.safe_write(destination_file, translated_content)
        self.logger.info("File complete: %s -> %s", source_file, destination_file)

    def build_destination_path(self, source_file: str) -> str:
        base_name = os.path.basename(source_file)
        stem, extension = os.path.splitext(base_name)
        new_name = f"{stem}{self.target_suffix.get().strip()}{extension}"

        if self.save_in_place.get():
            return os.path.join(os.path.dirname(source_file), new_name)

        relative_dir = os.path.relpath(os.path.dirname(source_file), self.source_dir.get().strip())
        return os.path.join(self.dest_dir.get().strip(), relative_dir, new_name)

    def safe_write(self, destination_file: str, content: str) -> None:
        temp_file = f"{destination_file}.tmp"
        with open(temp_file, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(temp_file, destination_file)

    def translate_content(self, content: str, filename: str, translator: GeminiBatchTranslator) -> str:
        if filename.endswith(".properties"):
            return self.translate_properties(content, translator)
        if filename.endswith(".xml"):
            return self.translate_xml(content, translator)
        if filename.endswith(".js"):
            return self.translate_js(content, translator)
        return content

    def translate_properties(self, content: str, translator: GeminiBatchTranslator) -> str:
        lines = content.splitlines()
        translatable_values: list[str] = []
        line_metadata: list[tuple[str, str, str] | None] = []

        for line in lines:
            stripped = line.strip()
            if not line or stripped.startswith("#") or stripped.startswith("!"):
                line_metadata.append(None)
                continue

            separator_index = self.find_properties_separator(line)
            if separator_index is None:
                line_metadata.append(None)
                continue

            key = line[:separator_index]
            separator = line[separator_index]
            value = line[separator_index + 1:]
            line_metadata.append((key, separator, value))
            translatable_values.append(value)

        translated_values = translator.translate_batch(translatable_values)
        translated_iter = iter(translated_values)
        rebuilt_lines: list[str] = []

        for original_line, metadata in zip(lines, line_metadata):
            if metadata is None:
                rebuilt_lines.append(original_line)
                continue

            key, separator, _ = metadata
            rebuilt_lines.append(f"{key}{separator}{next(translated_iter)}")

        trailing_newline = "\n" if content.endswith("\n") else ""
        return "\n".join(rebuilt_lines) + trailing_newline

    @staticmethod
    def find_properties_separator(line: str) -> int | None:
        escaped = False
        for index, char in enumerate(line):
            if escaped:
                escaped = False
                continue
            if char == "\\":
                escaped = True
                continue
            if char in ("=", ":"):
                return index
        return None

    def translate_xml(self, content: str, translator: GeminiBatchTranslator) -> str:
        try:
            root = ET.fromstring(content)
        except ET.ParseError as exc:
            self.logger.error("XML parse failed. Returning original content. Error: %s", exc)
            return content

        elements: list[ET.Element] = []
        texts: list[str] = []
        for element in root.iter():
            if element.text and element.text.strip() and len(element) == 0:
                elements.append(element)
                texts.append(element.text)

        translated_texts = translator.translate_batch(texts)
        for element, translated in zip(elements, translated_texts):
            element.text = translated

        return ET.tostring(root, encoding="unicode")

    def translate_js(self, content: str, translator: GeminiBatchTranslator) -> str:
        matches = list(JS_ASSIGNMENT_PATTERN.finditer(content))
        if not matches:
            return content

        texts = [match.group("text") for match in matches]
        translated_texts = translator.translate_batch(texts)

        result_parts: list[str] = []
        last_index = 0
        for match, translated in zip(matches, translated_texts):
            result_parts.append(content[last_index:match.start("text")])
            result_parts.append(translated)
            last_index = match.end("text")
        result_parts.append(content[last_index:])
        return "".join(result_parts)


if __name__ == "__main__":
    try:
        app = TranslationTool()
        app.mainloop()
    except Exception:
        with open("startup_error.log", "w", encoding="utf-8") as handle:
            traceback.print_exc(file=handle)
