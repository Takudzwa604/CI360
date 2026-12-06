FROM apache/airflow:3.4.0-python3.12

USER airflow

# The CI360 scripts and dbt each get their own virtual environment, so their
# packages never clash with the versions Airflow itself is pinned to.
# Versions match the local setup (main Python and dbt_ci360/.venv).
RUN python -m venv /opt/airflow/venvs/ci360 \
 && /opt/airflow/venvs/ci360/bin/pip install --no-cache-dir \
      "pymysql==1.1.2" "cryptography>=42" "python-dotenv>=1.0" \
      "pandas==3.0.1" "scikit-learn==1.8.0" "duckdb==2.0.1"

RUN python -m venv /opt/airflow/venvs/dbt \
 && /opt/airflow/venvs/dbt/bin/pip install --no-cache-dir \
      "dbt-core==1.12.7" "dbt-duckdb==1.11.1" "duckdb==2.0.1"
