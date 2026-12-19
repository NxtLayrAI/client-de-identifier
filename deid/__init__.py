import os

# The OCR library's Mac and Linux builds keep a device ID and queue usage events
# to send to Microsoft. Must be set before that library loads. See deid/ocr.py.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"
