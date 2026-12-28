FROM python:3.13-slim

RUN apt-get update \
    && apt-get install --yes --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src

# Speech recognition makes the image much bigger, so it is off by default.
ARG EXTRAS=""
RUN pip install --no-cache-dir ".${EXTRAS}"

# The files next to the videos should belong to the user, not to root.
RUN mkdir /config && chmod 777 /config
USER 1000:1000

ENV JVT_IN_DOCKER=1 JVT_HOME=/config JVT_HOST=0.0.0.0 HF_HOME=/config/huggingface
VOLUME /config
EXPOSE 8099
CMD ["jvt", "serve"]
