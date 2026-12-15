"""
### CI360 refresh pipeline

Rebuilds every derived table the CI360 API serves, in dependency order:

1. **check_mysql**: confirm the database is reachable (it needs the Clarkson VPN).
2. **land_transactions**: convert the transactions extract to month-partitioned
   Parquet, replacing the months it contains (about 20 s for the full file).
3. **dbt_build**: build the dbt models on DuckDB (incremental from staging on: only
   new months are read), snapshot the customer profile (snap_customers: the only
   history that cannot be rebuilt, so ci360_dbt.duckdb must be kept) and run the tests.
4. **push_metrics**: copy the tested tables to MySQL (refuses unless every test passed).
5. **score_churn**: retrain the churn model and score every customer.
6. **build_crm_customers**: build `crm_customers` (segments, risk, revenue at risk).

A failed task stops everything downstream, so the API never serves tables built
from untested or partial data. MySQL tasks retry, because the usual failure is a
dropped VPN connection; dbt does not, because its failures are real test failures.
The source tables and foreign keys are one-time setup and are not part of this DAG.
"""
import os
from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

PROJECT = os.environ.get("CI360_PROJECT", "/opt/ci360")
PY = "/opt/airflow/venvs/ci360/bin/python"
DBT = "/opt/airflow/venvs/dbt/bin/dbt"

# Retries for steps that talk to MySQL over the VPN.
MYSQL_RETRY = {"retries": 3, "retry_delay": timedelta(minutes=5)}

with DAG(
    dag_id="ci360_refresh",
    description="dbt build -> push to MySQL -> churn scoring -> CRM table",
    doc_md=__doc__,
    schedule="@weekly",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    tags=["ci360", "dbt", "mysql"],
    default_args={"owner": "ci360"},
) as dag:
    common = {"cwd": PROJECT, "env": {"PYTHONUNBUFFERED": "1"}, "append_env": True}

    check_mysql = BashOperator(
        task_id="check_mysql",
        bash_command=f"{PY} airflow/check_mysql.py",
        retries=3,
        retry_delay=timedelta(minutes=2),
        execution_timeout=timedelta(minutes=5),
        **common,
    )

    land_transactions = BashOperator(
        task_id="land_transactions",
        bash_command=f"{PY} land_transactions.py",
        retries=0,
        execution_timeout=timedelta(minutes=15),
        **common,
    )

    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command=f"cd dbt_ci360 && {DBT} deps --profiles-dir . && {DBT} build --profiles-dir .",
        retries=0,
        execution_timeout=timedelta(minutes=45),
        **common,
    )

    push_metrics = BashOperator(
        task_id="push_metrics",
        bash_command=f"{PY} push_metrics.py",
        execution_timeout=timedelta(hours=1),
        **MYSQL_RETRY,
        **common,
    )

    score_churn = BashOperator(
        task_id="score_churn",
        bash_command=f"{PY} score_churn.py",
        execution_timeout=timedelta(hours=2),
        **MYSQL_RETRY,
        **common,
    )

    build_crm = BashOperator(
        task_id="build_crm_customers",
        bash_command=f"{PY} build_crm_customers.py",
        execution_timeout=timedelta(hours=1),
        **MYSQL_RETRY,
        **common,
    )

    check_mysql >> land_transactions >> dbt_build >> push_metrics >> score_churn >> build_crm
