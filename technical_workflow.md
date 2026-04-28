# LingoSync: Technical Workflow

This document provides a detailed technical overview of the LingoSync translation tool.

## Core Technologies

-   **GUI Framework:** `Tkinter` (via Python's standard library)
-   **File System & OS Operations:** `os`, `shutil`, `re` (for regular expressions)
-   **Translation Engine:** `google.generativeai` (Gemini API)
-   **Threading:** `threading` (to keep the GUI responsive during long operations)
-   **Logging:** `logging`
-   **XML Parsing:** `xml.etree.ElementTree`

## File Structure

-   `translation_tool.py`: The main executable script containing all the application logic.
-   `translation_tool.log`: A detailed, timestamped log file that is overwritten each time the application runs.
-   `console_output.log`: A raw log that captures all standard output (`stdout`) and standard error (`stderr`) from the script, primarily for debugging startup issues.

## Workflow Logic

The application logic is contained within the `TranslationTool` class.

### 1. Initialization (`__init__`)

-   The main Tkinter window is created and configured.
-   `StringVar`, `BooleanVar`, etc., are initialized to hold the state of the UI widgets (e.g., directory paths, API key).
-   A dictionary `self.translation_cache = {}` is created to store translations in memory for the current session, avoiding redundant API calls for identical strings.
-   The `setup_logging()` and `setup_ui()` methods are called.

### 2. UI Setup (`setup_ui`)

-   The main window is organized into themed frames (`ttk.LabelFrame`) for Configuration, Translation Settings, and Execution.
-   All widgets (labels, entries, buttons, dropdowns, checkbox, and the scrolled text for logging) are created and placed in the grid layout.
-   The "Start Translation" button is initially disabled. It only becomes active after a successful connection to the Gemini API is established.
-   The "Save in source directory" checkbox is linked to the `toggle_dest_dir` method.

### 3. API Connection (`initialize_gemini_client`)

-   This method is triggered by the "Connect to API" button.
-   It retrieves the API key from the input field.
-   It configures the `google.generativeai` library with the key.
-   It calls `genai.list_models()` to fetch all available models and dynamically populates the "Gemini Model" dropdown with those that support content generation.
-   It creates a `GenerativeModel` instance to verify the connection and enables the "Start Translation" button upon success.

### 4. Translation Process (Multi-threaded)

1.  **`start_translation_thread`:**
    -   Triggered by the "Start Translation" button.
    -   Disables the start button to prevent multiple runs.
    -   Creates and starts a new `threading.Thread`, setting its target to `self.run_translation_logic`. This ensures the UI remains responsive while the file operations and API calls are in progress.

2.  **`run_translation_logic` (Background Thread):**
    -   Retrieves all settings from the UI variables.
    -   Validates the source and destination (if applicable) directories.
    -   Uses `os.walk()` to recursively scan the source directory.
    -   For each file, it uses a regular expression (`_[a-z]{2}(_[A-Z]{2})?\.`) to check if the filename already contains a locale code.
    -   If a file has a translatable extension (`.properties`, `.js`, `.xml`) and does **not** have a locale code, it calls `self.process_file`.
    -   Once the scan is complete, it calls `self.translation_finished` to update the UI.

3.  **`process_file` (Background Thread):**
    -   Takes the details of a single source file.
    -   Determines the destination path based on whether the "Save in place" checkbox is ticked.
    -   Constructs the new filename by inserting the user-defined suffix (e.g., `_es_ES`) before the file extension.
    -   Reads the source file content.
    -   Calls `self.translate_content` to get the translated version.
    -   Writes the new content to the destination file, ensuring `utf-8` encoding.

### 5. Content Translation Logic

1.  **`translate_content`:**
    -   Acts as a router, checking the file extension. It calls the appropriate specialized function (`translate_properties`, `translate_js`, or `translate_xml`).

2.  **`translate_properties`:**
    -   Splits the file content by line.
    -   For each line, it checks if it's a valid key-value pair.
    -   If it is, it extracts the value and passes it to `translate_text`.
    -   It reconstructs the line with the translated value and reassembles the file.

3.  **`translate_js`:**
    -   Uses a regular expression (`(message\[\d+\]\s*=\s*")([^"]+)(".*)`) to find and capture the text within JavaScript array assignments (e.g., `message[101] = "This text";`).
    -   For each match, it calls `translate_text` on the captured group and reconstructs the line.

4.  **`translate_xml`:**
    -   Uses Python's `xml.etree.ElementTree` to parse the XML content.
    -   It iterates through every element in the tree.
    -   It calls `translate_text` on the `elem.text` (content within a tag) and `elem.tail` (content after a tag) if they exist.
    -   It rebuilds and returns the translated XML tree as a string.

5.  **`translate_text` (Core AI Function):**
    -   This is the central function that communicates with the Gemini API.
    -   It first checks the in-memory `self.translation_cache` to see if the exact string has already been translated in the current session. If so, it returns the cached result.
    -   It calls `build_system_prompt` to create a detailed set of instructions for the AI model, specifying the target language and file type.
    -   It makes the API call to `model.generate_content()` with a 60-second timeout.
    -   It includes a retry loop that will attempt the API call up to 3 times with an exponential backoff (a waiting period that doubles after each failure) to handle temporary network issues or API timeouts.
    -   If the translation is successful, it stores the result in the cache and returns it.
    -   If all retries fail, it logs an error and returns the original text prefixed with `[TRANSLATION_ERROR]`.
