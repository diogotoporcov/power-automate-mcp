# OCR actions

## Select an OCR engine

Use Windows OCR with an installed recognition language. For Tesseract, choose a built-in language or set `use_other_language` and provide `language_abbreviation` and `language_data_path` for the language data. The Designer flags the OCR engine variable option as deprecated. Choose `predefined` only if the flow already provides an OCR engine variable. Pass it as a direct reference.

Extract text from a file, the foreground window or the screen. Use a specific subregion to isolate a label. Adjust width and height multipliers together to enlarge small text. Language, scaling and character shape can affect accents, punctuation and numeric values. Check the result before converting it to a number.

Use `if_ocr.if_text_on_screen` with a `then` body and optional `else`. The serializer supplies the closing `END`. Use the match coordinates inside the successful branch. Use `wait_ocr.wait_for_text_on_screen` with a positive top-level `timeout_seconds` to bound the wait. If a timeout variable also receives a coordinate, initialize it before the wait. The wait reads the previous value and then writes the coordinate. Enable `is_regex` for patterns. Use coordinates from a positive match. A successful disappearance check establishes absence. Image-relative regions require existing flow resources. Serialization does not create them.

The following example reads an image without using the desktop as input.

<!-- serialize:ocr -->

```json
{
  "actions": [
    {
      "action": "ocr.extract_text_with_ocr",
      "parameters": {
        "ocr_source": "file",
        "image_file": "C:\\Input\\Report.png"
      },
      "outputs": {
        "ocr_text": "Result"
      }
    }
  ],
  "separator": "lf"
}
```

<!-- serialize:ocr -->

```text
OCR.ExtractTextWithOCR.ExtractTextFromFileWithWindowsOcr ImageFile: $'''C:\\Input\\Report.png''' WindowsOcrLanguage: OCR.WindowsOcrLanguage.English ImageWidthMultiplier: 1 ImageHeightMultiplier: 1 OcrText=> Result
```
