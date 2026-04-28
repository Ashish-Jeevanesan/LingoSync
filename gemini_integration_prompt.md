# Gemini API Integration Prompt for Translation Tool

## Context
You have an existing Python Tkinter application (`translation_tool.py`) that processes localization files (`.properties`, `.js`, `.xml`) by scanning for files with `_en_JP` suffix and creating translated versions with a new suffix (e.g., `_es_ES`).

Currently, the `translate_text()` method is a placeholder that just wraps text with `[LANG]` markers. You need to implement **real translation using Google's Gemini API**.

---

## Objectives

### Primary Goal
Integrate Google Gemini API to provide high-quality, context-aware translations while:
- Maintaining the existing UI/UX
- Preserving file structure and formatting
- Handling batch operations efficiently
- Supporting multiple target languages
- Providing clear logging and error handling

### Key Requirements
1. **Support multiple file formats**: `.properties`, `.js`, `.xml`
2. **Batch processing**: Translate multiple files efficiently
3. **Context awareness**: Maintain terminology consistency across files
4. **Error resilience**: Graceful fallback on API failures
5. **Configurable**: Easy to switch API keys and models
6. **Logging**: Track all translation operations

---

## Implementation Specification

### Step 1: Setup & Dependencies

**Add to your imports:**
```python
import google.generativeai as genai
from typing import Optional
```

**Required Package:**
```bash
pip install google-generativeai
```

### Step 2: API Configuration

**Add new UI elements to `setup_ui()` method:**
- Input field for Gemini API key (password field)
- Dropdown to select Gemini model (options: `gemini-2.0-flash`, `gemini-1.5-pro`)
- Checkbox for "Use API Caching" (optional, for cost optimization)
- Display current API status (Connected/Not Connected)

**Store configuration as instance variables:**
```python
self.gemini_api_key = tk.StringVar()
self.gemini_model = tk.StringVar(value="gemini-2.0-flash")
self.use_caching = tk.BooleanVar(value=False)
```

### Step 3: Initialize Gemini Client

**Create a new method `initialize_gemini_client()`:**
- Validate API key is provided
- Initialize genai client with the API key
- Test connection by making a simple API call
- Log success/failure status
- Return boolean indicating success

**Error handling:**
- If API key is invalid: Log error, disable start button
- If connection fails: Show error message, suggest checking API key
- If quota exceeded: Log specific error, suggest waiting

### Step 4: Translation System Prompt Design

**Create a robust system prompt that:**

```
You are a professional localization specialist. Your task is to translate text content 
while preserving:
1. Technical terms and brand names (do not translate)
2. Variable placeholders like {0}, {1}, @{var_name}
3. HTML/XML tags and attributes
4. Line breaks and formatting characters
5. Special characters and encoding

Target Language: [LANGUAGE_NAME]

Rules:
- Maintain natural and professional tone
- Keep translations concise (similar length to original)
- For properties files: translate only the value, not the key
- For JavaScript: translate only the quoted string content
- For XML: translate text nodes and attributes marked as translatable
- If you encounter code/variable references, leave them unchanged
- Output ONLY the translated text, no explanations

Context: [INDUSTRY/DOMAIN] localization
```

### Step 5: Implement `translate_text()` Method

**Replace the placeholder with:**
```python
def translate_text(self, text: str, lang: str, file_type: str = "unknown") -> str:
    """
    Translate text using Gemini API
    
    Args:
        text: Text to translate
        lang: Target language code (e.g., 'es', 'fr')
        file_type: File type for context (properties, js, xml)
    
    Returns:
        Translated text or original text if translation fails
    """
    # Implementation details...
```

**Key features:**
- Check if client is initialized
- Build appropriate prompt based on file_type
- Handle API errors gracefully
- Implement retry logic (max 3 attempts with exponential backoff)
- Add timeout handling (30-second limit per request)
- Log all translation requests and responses
- Cache results to avoid duplicate translations

### Step 6: File-Type Specific Handlers

**Enhance existing methods:**

**For `translate_properties()`:**
- Extract key-value pairs correctly
- Only translate values, preserve keys
- Handle commented lines
- Support multi-line values

**For `translate_js()`:**
- Preserve message array structure
- Protect variable placeholders like {0}, {1}
- Handle escaped characters
- Maintain semicolons and formatting

**For `translate_xml()`:**
- Preserve XML structure and tags
- Translate only text content and translatable attributes
- Handle namespaces correctly
- Maintain CDATA sections

### Step 7: Batch Processing & Rate Limiting

**Implement:**
- Queue-based processing for multiple files
- Rate limiting (respect Gemini API quotas)
- Batch similar texts to improve efficiency
- Progress updates (X of Y files processed)
- Pause/Resume capability

### Step 8: Caching System

**Add optional caching layer:**
- Store translations in a SQLite database or JSON file
- Key: hash(original_text + lang + file_type)
- Value: translated_text
- Benefit: Avoid re-translating identical phrases, reduce API calls
- Add "Clear Cache" button in UI

### Step 9: Error Handling & Logging

**Handle these scenarios:**
1. Invalid API key
2. API quota exceeded
3. Network timeout
4. Malformed file content
5. Unsupported language code
6. Rate limiting (429 status)

**Log everything:**
- Timestamp of each translation request
- API response time
- Token usage (if available)
- Any errors with full stack trace
- Success rate statistics

### Step 10: Performance Optimization

**Considerations:**
- Use `gemini-2.0-flash` for speed (faster, cheaper)
- Use `gemini-1.5-pro` only for complex content needing more context
- Implement request batching (combine multiple short texts)
- Add progress bar to UI showing processing status
- Consider using Gemini's "Cached Content" feature for system prompts (saves tokens on repeated calls)

---

## Language Code Mapping

Support common language codes:
```python
LANGUAGE_NAMES = {
    'es': 'Spanish',
    'fr': 'French',
    'de': 'German',
    'it': 'Italian',
    'pt': 'Portuguese',
    'ja': 'Japanese',
    'zh': 'Simplified Chinese',
    'ko': 'Korean',
    'ru': 'Russian',
    'ar': 'Arabic',
    # Add more as needed
}
```

---

## Testing Checklist

Before deployment:
- ✅ Test with sample `.properties` file
- ✅ Test with sample `.js` file
- ✅ Test with sample `.xml` file
- ✅ Verify variable placeholders are preserved
- ✅ Test with multiple languages
- ✅ Test API error handling (use invalid key)
- ✅ Test rate limiting behavior
- ✅ Verify logging output
- ✅ Check file encoding (UTF-8)
- ✅ Test with large batch of files
- ✅ Verify cache functionality (if implemented)

---

## Optional Enhancements

1. **Glossary Support**: Load industry-specific terms to prevent mistranslation
2. **Quality Scoring**: Ask Gemini to rate translation confidence
3. **Translation Memory**: Build a glossary from previous successful translations
4. **Parallel Processing**: Process multiple files simultaneously
5. **Undo Feature**: Ability to revert to original files if translation fails
6. **A/B Testing**: Compare Gemini results with other translation services
7. **Prompt Versioning**: Track and compare different system prompts
8. **Web Dashboard**: Real-time monitoring of translation jobs

---

## Cost Estimation

**Google Gemini API Pricing (approx):**
- Input: $0.075 per million tokens
- Output: $0.30 per million tokens

**Example:**
- Average localization file: 2,000-5,000 tokens
- 100 files to translate: ~300,000 tokens input + ~100,000 tokens output
- **Estimated cost: ~$0.04 USD** (very affordable)

---

## API Reference

**Key Gemini API Methods:**
```python
genai.configure(api_key=key)
model = genai.GenerativeModel("gemini-2.0-flash")
response = model.generate_content(prompt, generation_config=...)
```

**Configuration Options:**
- `temperature`: 0.3 (low for consistent translations)
- `top_p`: 0.9 (balance diversity and coherence)
- `max_output_tokens`: 500 (sufficient for translations)

---

## File Structure After Implementation

```
translation_tool.py (updated)
├── TranslationTool class
│   ├── __init__()
│   ├── setup_ui() [UPDATED: add API config section]
│   ├── setup_logging()
│   ├── initialize_gemini_client() [NEW]
│   ├── translate_text() [UPDATED: actual Gemini API call]
│   ├── translate_properties() [UPDATED: improved]
│   ├── translate_js() [UPDATED: improved]
│   ├── translate_xml() [UPDATED: improved]
│   ├── build_system_prompt() [NEW]
│   ├── validate_translation() [NEW]
│   └── cache_translation() [NEW - optional]
├── TextHandler class [existing]
└── Main execution [existing]
```

---

## Next Steps

1. **Implement Step 1-5** first (basic integration)
2. **Test** with sample files
3. **Add Steps 6-7** (file-type enhancements)
4. **Implement Steps 8-9** (error handling)
5. **Optimize with Step 10** (performance)
6. **Optional**: Add enhancements from "Optional Enhancements" section

---

## Questions to Clarify

Before starting implementation:
1. Do you want API key stored in UI temporarily, or saved to a config file?
2. Should translations be cached between sessions?
3. Do you need support for custom glossaries/terminology?
4. Any specific industries/domains where terminology should be preserved?
5. Should failed translations fall back to original text or skip the file?
6. Do you need progress bar/ETA for large batch operations?
7. Any language-specific formatting rules you use in your ERP system?

---

**Ready to implement? Let me know and I can create the complete updated code!**
