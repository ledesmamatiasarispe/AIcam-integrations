# Lo que necesitan el motor y la ronda: video, visión y reconocimiento. El código no va acá adentro: se monta desde avisos/.
FROM alexxit/go2rtc:1.9.14 AS go2rtc
FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg mesa-va-drivers mesa-vulkan-drivers libvulkan1 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "numpy<3" "opencv-python-headless<5" "openvino<2027" "onnxruntime<2" "tokenizers<1" "pillow<14" "scipy<2" "pywebpush<3"
# aparte, porque reemplaza al onnxruntime común: es el que usa la placa de video
RUN python -m venv --system-site-packages /gpu && /gpu/bin/pip install --no-cache-dir "onnxruntime-webgpu<2"
COPY --from=go2rtc /usr/local/bin/go2rtc /usr/local/bin/go2rtc
