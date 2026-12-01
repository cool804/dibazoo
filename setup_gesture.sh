#!/usr/bin/env bash
# 成員 A：辨識端一鍵安裝（在 repo 根目錄執行：bash setup_gesture.sh）
set -e
cd "$(dirname "$0")"

echo "[1/4] 安裝系統套件"
sudo apt install -y python3-picamera2 python3-opencv python3-flask python3-numpy mosquitto mosquitto-clients

echo "[2/4] 建立虛擬環境 .venv-a（沿用系統的 OpenCV、Picamera2）"
python3 -m venv --system-site-packages .venv-a
.venv-a/bin/python -c "import numpy; open('.venv-a/constraints.txt','w').write('numpy=='+numpy.__version__+'\n')"
.venv-a/bin/pip install --only-binary=:all: -c .venv-a/constraints.txt -r requirements-gesture.txt

echo "[3/4] 下載 MediaPipe 手部模型並取出關鍵點模型"
mkdir -p models
wget -q -O models/hand_landmarker.task \
  https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task
python3 -m zipfile -e models/hand_landmarker.task models/
ls -lh models

echo "[4/4] 檢查環境"
.venv-a/bin/python -c "import cv2, numpy, flask, paho.mqtt; from ai_edge_litert.interpreter import Interpreter; from picamera2 import Picamera2; Interpreter(model_path='models/hand_landmarks_detector.tflite').allocate_tensors(); print('ENV OK | cv2', cv2.__version__, '| numpy', numpy.__version__)"
echo "完成。執行：.venv-a/bin/python gesture_node.py   （只看辨識：加 --no-mqtt）"
