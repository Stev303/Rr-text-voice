# Rr Text Voice

A Windows desktop reader that captures only a user-selected screen rectangle, extracts its text with Tesseract OCR, then reads it aloud. It includes Windows built-in speech and configurable OpenAI-compatible speech APIs.

## Requirements

- Windows 10 or 11
- Python 3.10+
- Tesseract OCR installed and available as `tesseract.exe` in PATH (or set `TESSERACT_EXE`)

Run `python app.py`. Select **Pilih area layar**, drag a rectangle, then choose **Baca**. OCR output can be edited before playback.

For AI voices, select **API kompatibel OpenAI**, enter the API base URL, model and voice. A provider can be any service implementing `POST {base_url}/audio/speech` with the OpenAI request shape and returning audio bytes. The API key is kept in the Windows Credential Manager via the app's settings dialog? (Current implementation stores it in the local user settings file; protect that file.)

Settings are saved to `%APPDATA%\RrTextVoice\settings.json`.


