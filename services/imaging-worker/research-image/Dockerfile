FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
WORKDIR /processor
RUN --mount=type=bind,source=.,target=/materials,readonly \
    cd /materials && \
    echo '9cd4485eaabe39eee720ad2b189236fbd97ff5328013543ccdd0401704a42929  simpleitk-2.6.0-cp311-abi3-manylinux_2_28_x86_64.whl' | sha256sum -c - && \
    python -I -B -m pip install --disable-pip-version-check --no-index --no-deps --no-cache-dir --no-compile \
    /materials/simpleitk-2.6.0-cp311-abi3-manylinux_2_28_x86_64.whl
COPY crop.py .
ENV ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=1 OMP_NUM_THREADS=1
USER 65534:65534
ENTRYPOINT ["python","-I","-B","/processor/crop.py"]
