"""Isolated Linux PostgreSQL/RQ/backup acceptance; publishes no host ports.

Build invoice-platform:spike first. Uses only synthetic test data and removes
its own containers/network at exit; existing Docker resources are untouched.
"""
import os
import secrets
import subprocess
import time
import uuid


def run(*args,**kwargs):
    return subprocess.run(['docker',*args],check=True,**kwargs)


def main():
    prefix='invoice-validation-'+uuid.uuid4().hex[:12]
    network=prefix+'-net';database=prefix+'-db';redis=prefix+'-redis'
    env={**os.environ,'POSTGRES_PASSWORD':secrets.token_hex(24)}
    created=[]
    run('network','create',network)
    try:
        for image in ('postgres:17-bookworm','redis:7.4-bookworm'):run('pull',image)
        run('run','-d','--name',database,'--network',network,'--network-alias','db',
            '-e','POSTGRES_USER=invoice','-e','POSTGRES_DB=invoice_test','-e','POSTGRES_PASSWORD',
            'postgres:17-bookworm',env=env);created.append(database)
        run('run','-d','--name',redis,'--network',network,'--network-alias','redis',
            'redis:7.4-bookworm');created.append(redis)
        for _ in range(60):
            ready=subprocess.run(['docker','exec',database,'pg_isready','-U','invoice','-d','invoice_test'],capture_output=True)
            if ready.returncode==0:break
            time.sleep(1)
        else:raise RuntimeError('PostgreSQL did not become ready')
        env.update(INVOICE_MODE='server',INVOICE_ORIGIN='https://testserver',INVOICE_DATA_ROOT='/tmp/invoice-validation',
                   INVOICE_INTEGRATION_DATABASE_URL='postgresql+psycopg://invoice:'+env['POSTGRES_PASSWORD']+'@db:5432/invoice_test',
                   INVOICE_INTEGRATION_REDIS_URL='redis://redis:6379/15')
        args=['run','--rm','--network',network]
        for key in ('INVOICE_MODE','INVOICE_ORIGIN','INVOICE_DATA_ROOT','INVOICE_INTEGRATION_DATABASE_URL','INVOICE_INTEGRATION_REDIS_URL'):args+=['-e',key]
        args+=['invoice-platform:spike','sh','-c',
               'pg_dump --version && pip install --quiet --target /tmp/testdeps pytest==8.4.1 '
               '&& PYTHONPATH=/tmp/testdeps python -m pytest tests/test_platform_api.py tests/test_platform_backup.py tests/test_platform_privacy.py tests/test_platform_postgres.py -q -p no:cacheprovider']
        run(*args,env=env)
        print('Linux services acceptance passed; no host ports were published.')
    finally:
        for name in reversed(created):subprocess.run(['docker','rm','-f','-v',name],check=False)
        subprocess.run(['docker','network','rm',network],check=False)


if __name__=='__main__':main()
