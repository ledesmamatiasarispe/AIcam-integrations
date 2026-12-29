FROM python:3.11 AS build
RUN apt-get update && apt-get install --no-install-recommends -y cmake libgl1 git
WORKDIR /yolov9
RUN git clone --depth 1 https://github.com/WongKinYiu/yolov9.git .
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir -r requirements.txt && pip install --no-cache-dir onnx==1.18.0 onnxruntime onnxscript onnxsim
ADD https://github.com/WongKinYiu/yolov9/releases/download/v0.1/yolov9-s-converted.pt yolov9-s.pt
RUN sed -i "s/map_location='cpu')/map_location='cpu', weights_only=False)/g" models/experimental.py
RUN mkdir /sal; for t in 320 640; do python3 export.py --weights ./yolov9-s.pt --imgsz $t --simplify --include onnx && mv yolov9-s.onnx /sal/yolov9-s-$t.onnx || exit 1; done
