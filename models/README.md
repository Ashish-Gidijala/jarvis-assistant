# Local models

`Setup JARVIS.bat` downloads all of these for you. To do it by hand, put each file in this `models/` folder with the exact filename shown.

| File | Used for | Get it from |
|---|---|---|
| `kokoro-v1.0.onnx` | Text-to-speech voice | [thewh1teagle/kokoro-onnx releases](https://github.com/thewh1teagle/kokoro-onnx/releases) (model-files) |
| `voices-v1.0.bin` | TTS voice pack | same release as above |
| `face_detection_yunet.onnx` | Face detection | [opencv_zoo / face_detection_yunet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet), rename the downloaded file |
| `face_recognition_sface.onnx` | Face recognition | [opencv_zoo / face_recognition_sface](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface), rename the downloaded file |
| `gesture_recognizer.task` | Hand gestures | [MediaPipe gesture recognizer](https://ai.google.dev/edge/mediapipe/solutions/vision/gesture_recognizer#models) |
| `speaker_titanet_small.onnx` | Voice ID | [sherpa-onnx speaker-recognition models](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models), `nemo_en_titanet_small.onnx`, renamed |
| `isnet-general-use.onnx` | Background removal (optional) | [rembg releases](https://github.com/danielgatis/rembg/releases) |

Whisper (speech-to-text) and openWakeWord models download automatically on first run.
