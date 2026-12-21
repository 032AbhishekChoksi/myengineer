FROM python:3.12-slim

RUN useradd --create-home --uid 1000 proxyuser
USER proxyuser
WORKDIR /app
COPY app.py /app/app.py
EXPOSE 3128
CMD ["python", "/app/app.py"]
