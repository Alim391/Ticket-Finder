FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
# приложение работает не от root: при уязвимости в коде у атакующего не будет прав root внутри контейнера
RUN useradd --system --uid 10001 --no-create-home app
USER app
