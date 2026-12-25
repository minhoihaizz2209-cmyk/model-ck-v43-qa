# CHƯA CHẠY THỬ: máy phát triển không có Docker. Kiểm tra trên server trước khi tin dùng.
# docker build -t model-ck-v41 .
# docker run -d --name ck --network host --restart unless-stopped --memory 512m -v ck_data:/app/data -v ck_logs:/app/logs model-ck-v41
# Máy chủ chỉ nghe trên 127.0.0.1 của server. Truy cập riêng tư qua SSH: ssh -L 8766:127.0.0.1:8766 USER@SERVER
FROM python:3.13-slim
ENV PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY . .
RUN useradd --create-home ck && mkdir -p data logs && chown -R ck data logs reports
USER ck
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8766/health', timeout=4)"]
CMD ["python", "-m", "v41.server", "--supervise"]
