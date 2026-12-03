FROM python:3.10-slim

# Mencegah Python membuat file .pyc dan memastikan log langsung tampil
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FLASK_APP=run.py \
    FLASK_HOST=0.0.0.0 \
    FLASK_PORT=5000

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Salin seluruh kode aplikasi ke dalam container
COPY . .

# Buka port 5000 di dalam container
EXPOSE 5000

# Jalankan aplikasi Flask
CMD ["python", "run.py"]
