# 요약 모델 서버: llama.cpp의 llama-server (OpenAI 호환 API, 포트 8000)
# 모델 파일(GGUF)은 이미지에 넣지 않는다. 호스트 디렉터리를 /models로 마운트한다(RUN_GUIDE.md).
FROM ubuntu:26.04

# libgomp1: CPU 백엔드의 OpenMP. 전문가(MoE) 계산을 CPU가 맡으므로 필요하다
# curl: 아래 릴리스 다운로드와 상태 확인용
RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates curl libgomp1 && \
    rm -rf /var/lib/apt/lists/*

# llama.cpp 공식 릴리스 빌드(CUDA 12.8)를 그대로 쓴다. 빌드 번호와 체크섬을 고정한다.
# CUDA 12.8 빌드를 쓰는 이유와 cudart 묶음이 필요한 이유: TROUBLESHOOTING.md "llama.cpp 릴리스 빌드 고르기"
ARG LLAMA_CPP_BUILD=b12887
ARG LLAMA_SHA256=0093f3cfd7d5151dfb840f91577c46a12b35adfa8ce516b6b43892c9924d23eb
ARG CUDART_SHA256=818722a0c4204444997da2ceb7384b3d1e395434cc861eddd464ed04bfac4039

WORKDIR /opt/llama.cpp
RUN set -e; \
    base="https://github.com/ggml-org/llama.cpp/releases/download/${LLAMA_CPP_BUILD}"; \
    llama="llama-${LLAMA_CPP_BUILD}-bin-ubuntu-cuda-12.8-x64.tar.gz"; \
    cudart="cudart-llama-${LLAMA_CPP_BUILD}-bin-ubuntu-cuda-12.8-x64.tar.gz"; \
    curl -fsSLO "$base/$llama"; \
    curl -fsSLO "$base/$cudart"; \
    echo "$LLAMA_SHA256  $llama" | sha256sum -c -; \
    echo "$CUDART_SHA256  $cudart" | sha256sum -c -; \
    tar -xzf "$llama" --strip-components=1; \
    tar -xzf "$cudart" --strip-components=1; \
    rm "$llama" "$cudart"

ENV PATH="/opt/llama.cpp:$PATH" \
    LD_LIBRARY_PATH="/opt/llama.cpp"

COPY ./start.sh ./log-writer.sh /opt/
RUN chmod +x /opt/start.sh /opt/log-writer.sh

EXPOSE 8000

CMD ["/opt/start.sh"]
