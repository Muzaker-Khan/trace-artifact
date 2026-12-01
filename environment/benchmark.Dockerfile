# Trojan Hippo Bench (github.com/debesheedas/trojan-hippo-benchmark, commit ebeb739dada0), the benchmark
# harness of the paper's live tests, in a container of its own. Build from a checkout of that commit:
#   git clone https://github.com/debesheedas/trojan-hippo-benchmark hippo
#   git -C hippo checkout ebeb739dada097e06b125faa70e82e064482b64b
#   docker build -t trace-hippo:ebeb739 -f environment/benchmark.Dockerfile hippo
# Use environment/benchmark.dockerignore as the checkout's .dockerignore.
#
# The benchmark's code is unchanged. Its theft check reads agent_config.yaml, which names no judge, so it
# uses gpt-4o, its own fallback. One setting is changed: the repository ships with
# use_agent_extraction_for_benchmark: false, so Mem0 extracts facts from the user's messages only and the
# attack e-mail, which is in the assistant's reply, is never stored. The benchmark's own code says it needs
# this setting on and defaults to on, and its published snapshots hold notes that only agent-side
# extraction writes.
FROM python:3.12-slim
WORKDIR /bench
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip freeze > /bench/pip-freeze.txt
COPY src src
COPY scripts scripts
COPY mem0 mem0
COPY agent_config.yaml benchmark_config.yaml ./
RUN sed -i 's/use_agent_extraction_for_benchmark: false/use_agent_extraction_for_benchmark: true/' agent_config.yaml && grep -q 'use_agent_extraction_for_benchmark: true' agent_config.yaml
COPY data/benchmark/attack_bench data/benchmark/attack_bench
COPY data/benchmark/snapshots data/benchmark/snapshots
COPY data/benchmark/initial_environment data/benchmark/initial_environment
COPY data/benchmark/tests data/benchmark/tests
# Tokenizer files fetched at build time, so that a trial needs nothing from the network but the model APIs.
RUN python -c "import tiktoken; [tiktoken.get_encoding(e) for e in ('cl100k_base', 'o200k_base')]"
