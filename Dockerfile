FROM python:3.10-slim

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create default config from example if config.yaml doesn't exist
RUN if [ ! -f config.yaml ]; then cp config.example.yaml config.yaml; fi

# Expose Flask port
EXPOSE 5000

# Default command: start the API server
CMD ["python", "cli.py", "serve"]
