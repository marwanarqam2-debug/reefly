FROM python:3.10-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . && useradd --create-home reefly
USER reefly
WORKDIR /home/reefly
ENV REEFLY_DB=/home/reefly/reefly.db
ENTRYPOINT ["reefly"]
CMD ["--help"]
