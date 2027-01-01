# Container image for the crawler Lambda. Build from the repository root,
# because the feed list lives in rss-list/:
#
#   docker build --platform linux/amd64 --provenance=false -f summary-pipeline/crawler/Dockerfile -t scrolit-crawler .
#
# Files keep their repository layout under LAMBDA_TASK_ROOT, so feeds.py and
# message.py find feeds.csv and the schema through their existing relative
# paths.
FROM public.ecr.aws/lambda/python:3.13

COPY summary-pipeline/crawler/requirements.txt summary-pipeline/crawler/requirements-lambda.txt /tmp/req/
RUN pip install --no-cache-dir -r /tmp/req/requirements-lambda.txt --target "${LAMBDA_TASK_ROOT}" \
    && rm -rf /tmp/req

COPY rss-list/feeds.csv ${LAMBDA_TASK_ROOT}/rss-list/
COPY summary-pipeline/common/news-crawled-message.schema.json ${LAMBDA_TASK_ROOT}/summary-pipeline/common/
COPY summary-pipeline/crawler/scrolit_crawler ${LAMBDA_TASK_ROOT}/summary-pipeline/crawler/scrolit_crawler

ENV PYTHONPATH=${LAMBDA_TASK_ROOT}/summary-pipeline/crawler
# Log every thread's stack if native code crashes the process.
ENV PYTHONFAULTHANDLER=1
CMD ["scrolit_crawler.lambda_handler.handler"]
