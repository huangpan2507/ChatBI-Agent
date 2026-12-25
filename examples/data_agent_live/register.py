"""仅用于这套本地教学容器。新建一个只读用户和一个独立的 Superset 连接。"""
import secrets
import subprocess
from contextlib import closing
from pathlib import Path

import pymysql

from data_agent import migrate


# 凭据只经 stdin 进入 Superset，调用它的 ORM 加密保存。拒绝覆盖同名连接。
SETUP = """
import sys
from superset.app import create_app
app = create_app()
with app.app_context():
    from superset import db
    from superset.models.core import Database
    from superset.utils.database import get_or_create_db
    name = 'Doris_Imaging_Cloud'
    uri = 'mysql+mysqldb://imaging_reader:'+sys.stdin.read().strip()+'@imaging-data-agent-doris-1:9030/imaging_cloud?charset=utf8mb4'
    prev = db.session.query(Database).filter_by(database_name=name).one_or_none()
    if prev and prev.sqlalchemy_uri_decrypted != uri:
        raise ValueError('Database name in use')
    target = get_or_create_db(name, uri)
    target.expose_in_sqllab = True
    target.allow_dml = target.allow_ctas = target.allow_cvas = False
    with target.get_sqla_engine() as engine, engine.connect() as conn:
        print('Superset study count', conn.exec_driver_sql('SELECT COUNT(*) FROM dwd_dp_study_info').scalar())
    db.session.commit()
    print('DATABASE_ID', target.id)
"""


if __name__ == "__main__":
    pending = Path(".venv") / ".pending-imaging-password"
    with closing(migrate.connect()) as db, db.cursor() as cur:
        if db.host != "127.0.0.1" or db.port != 9030 or migrate.database() != "imaging_cloud":
            raise ValueError("只支持本次演示用本机 Doris")
        exists = any("imaging_reader" in row[0] for row in migrate.query(cur, "SHOW ALL GRANTS"))
        if exists and not pending.exists():
            raise ValueError("imaging_reader 已存在，请直接使用已注册的连接")
        if not pending.exists():
            password = 'Da_' + secrets.token_hex(20)
            pending.touch(mode=0o600, exist_ok=False)
            pending.write_text(password)
        password = pending.read_text()
        if not exists:
            cur.execute("CREATE USER 'imaging_reader'@'%%' IDENTIFIED BY %s", (password,))
        with pymysql.connect(host="127.0.0.1", port=9030, user="imaging_reader", password=password) as reader:
            cur.execute("GRANT SELECT_PRIV ON imaging_cloud.* TO 'imaging_reader'@'%'")
            with reader.cursor() as rc:
                rc.execute('SELECT COUNT(*) FROM imaging_cloud.dwd_dp_study_info')
                print("Doris study count", rc.fetchone()[0], flush=True)
    result = subprocess.run(['docker', 'exec', '-i', 'superset-superset-mcp-1', '/app/.venv/bin/python',
                             '-c', SETUP], text=True, input=password, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(result.stdout.replace(password, "***")[-1300:])
    if result.returncode:
        raise SystemExit(result.returncode)
    pending.unlink()
