FROM python:3.12-alpine

ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PYTHONUTF8=1 \
    PYTHONIOENCODING=utf-8

RUN adduser --disabled-password mesh && \
    mkdir -p /home/mesh/bbs/config /home/mesh/bbs/data /home/mesh/bbs/defaults && \
    chown -R mesh:mesh /home/mesh/bbs

WORKDIR /home/mesh/bbs

COPY requirements.txt ./
RUN pip install --no-cache-dir --break-system-packages -r requirements.txt

COPY *.py ./
COPY example_config.ini fortunes.txt ./defaults/
COPY docker/configini.sh ./configini.sh
RUN chmod 0755 ./configini.sh

USER mesh

VOLUME /home/mesh/bbs/config
VOLUME /home/mesh/bbs/data

WORKDIR /home/mesh/bbs/config

ENTRYPOINT ["/home/mesh/bbs/configini.sh"]
