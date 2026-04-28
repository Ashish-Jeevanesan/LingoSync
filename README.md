# 🌍 LingoSync: AI-Powered Bulk File Translator

A simple yet powerful GUI tool to automate the translation of localization files (`.properties`, `.js`, `.xml`) using the Gemini API.

## 📖 Overview

LingoSync is designed to streamline the localization process for developers and project managers. Instead of manually translating hundreds of text strings across different file types, this tool provides a simple interface to:
- Scan a source directory for base English localization files.
- Automatically translate the text content to a specified target language using AI.
- Generate new, translated files in either a separate destination folder or alongside the original source files.

## ✨ Features

- **Simple Graphical User Interface:** No command-line knowledge needed.
- **Bulk File Processing:** Recursively scans a directory to find and process all relevant files.
- **Multi-File Support:** Intelligently parses and translates `.properties`, `.js`, and `.xml` files.
- **AI-Powered Translation:** Integrates with the Google Gemini API for high-quality, context-aware translations.
- **Dynamic Model Selection:** Automatically fetches and lists available Gemini models after you connect with your API key.
- **Flexible Output:** Choose to save translated files to a separate backup directory or create them right next to the original source files.
- **Live Logging:** View the progress in real-time in the application's log window and review the details in a persistent `translation_tool.log` file.
- **Robust Error Handling:** Includes built-in checks for missing libraries and API connection issues.

## 🚀 How to Use

1.  **Install Dependencies:** Before running, ensure you have the necessary Python library installed. Open your command line or terminal and run:
    ```sh
    pip install google-generativeai
    ```

2.  **Run the Tool:** Navigate to this directory in your terminal and run the script:
    ```sh
    python translation_tool.py
    ```

3.  **Configure Settings:**
    - **Source/Destination:** Select the source directory to scan and a destination directory for the output files.
    - **Save Mode:** Alternatively, select "Save in Source Directory" to have translated files created next to the originals.
    - **API Key:** Paste your Google Gemini API key and click **"Connect to API"**. The status will update and the model list will populate.
    - **Language & Suffix:** Enter the two-letter code for your target language (e.g., `es` for Spanish) and the desired file suffix (e.g., `_es_ES`).

4.  **Start Translation:** Click the **"Start Translation"** button.

5.  **Monitor Progress:** Watch the log window for real-time updates on the files being processed. A final summary will appear when the task is complete. Check the `console_output.log` and `translation_tool.log` files for a complete record.
