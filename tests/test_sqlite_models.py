import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import SQLModel, Session, create_engine


ROOT = Path(__file__).resolve().parents[1]


def load_models():
    spec = importlib.util.spec_from_file_location("sqlite_models", ROOT / "src/plugins/gokz/db/models.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SQLiteModelsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = load_models()
        spec = importlib.util.spec_from_file_location("database_migration", ROOT / "src/plugins/gokz/db/migration.py")
        cls.migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.migration)

    def test_user_compliment_and_daily_map_tables_are_created(self):
        models = self.models
        engine = create_engine("sqlite://")
        SQLModel.metadata.create_all(engine)

        self.assertEqual(
            inspect(engine).get_table_names(),
            [
                "bot_binding_code_redemption",
                "bot_platform_preferences",
                "qqbot_complimented_native_run",
                "qqbot_complimented_runs",
                "qqbot_daily_map_assignments",
                "qqbot_daily_map_cache",
                "qqbot_group_compliment_setting",
                "qqbot_group_server_settings",
                "qqbot_users",
            ],
        )
        self.assertEqual(
            inspect(engine).get_unique_constraints("qqbot_daily_map_assignments")[0]["column_names"],
            ["qid", "assignment_date", "daily_type"],
        )

        with Session(engine) as session:
            session.add(models.User(qid="qid", name="name", steamid="76561198000000001"))
            session.add(models.ComplimentedRun(record_id=123))
            session.add(models.ComplimentedNativeRun(record_uuid="test-run"))
            session.add(models.GroupServerSetting(group_id="group", server_group="axekz"))
            session.commit()
            self.assertEqual(session.get(models.User, "qid").steamid, "76561198000000001")
            self.assertIsNotNone(session.get(models.ComplimentedRun, 123))
            self.assertIsNotNone(session.get(models.ComplimentedNativeRun, "test-run"))
            self.assertEqual(session.get(models.GroupServerSetting, "group").server_group, "axekz")


    def test_fresh_database_and_repeated_startup(self):
        engine = create_engine("sqlite://")
        self.migration.initialize_database(engine)
        self.migration.initialize_database(engine)
        self.assert_user_schema(engine)
        self.assert_binding_insert(engine)

    def test_existing_current_unversioned_database(self):
        engine = self.legacy_database()
        with engine.begin() as conn:
            conn.exec_driver_sql("ALTER TABLE qqbot_users DROP COLUMN game")
            conn.exec_driver_sql("ALTER TABLE qqbot_users DROP COLUMN cs2kz_mode")
        self.migration.initialize_database(engine)
        self.assert_user_schema(engine)
        self.assert_binding_insert(engine)

    def legacy_database(self):
        engine = create_engine("sqlite://")
        with engine.begin() as connection:
            connection.execute(text("""
                CREATE TABLE qqbot_users (
                    qid VARCHAR NOT NULL PRIMARY KEY, name VARCHAR NOT NULL,
                    steamid VARCHAR NOT NULL, game VARCHAR(20) NOT NULL,
                    mode VARCHAR NOT NULL, cs2kz_mode VARCHAR(20) NOT NULL,
                    created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL
                )
            """))
            for qid, game, mode in (("1", "gokz", "SKZ"), ("2", "cs2kz", "kz_timer")):
                connection.execute(text("""
                    INSERT INTO qqbot_users VALUES
                    (:qid, '玩家', :steamid, :game, :mode, 'vanilla',
                     '2026-01-01 12:00:00', '2026-02-01 13:00:00')
                """), dict(qid=qid, steamid="7656119800000000" + qid, game=game, mode=mode))
        return engine

    def test_legacy_upgrade_preserves_bindings_modes_and_timestamps(self):
        engine = self.legacy_database()
        columns = "qid, name, steamid, mode, created_at, updated_at"
        with engine.connect() as connection:
            before = connection.execute(text(f"SELECT {columns} FROM qqbot_users ORDER BY qid")).all()
        self.migration.initialize_database(engine)
        self.migration.initialize_database(engine)
        self.assert_user_schema(engine)
        with engine.connect() as connection:
            self.assertEqual(connection.execute(text(f"SELECT {columns} FROM qqbot_users ORDER BY qid")).all(), before)
        self.assert_binding_insert(engine)

    def test_steamid64_conversion_preserves_platforms_and_preferences(self):
        engine = self.legacy_database()
        with engine.begin() as conn:
            conn.exec_driver_sql("UPDATE qqbot_users SET steamid = 'STEAM_0:1:6172' WHERE qid = '1'")
            conn.exec_driver_sql("UPDATE qqbot_users SET steamid = '[U:1:12346]' WHERE qid = '2'")
        self.migration.initialize_database(engine)
        with engine.begin() as conn:
            self.assertEqual(conn.exec_driver_sql(
                "SELECT steamid, mode, updated_at FROM qqbot_users ORDER BY qid"
            ).all(), [
                ("76561197960278073", "SKZ", "2026-02-01 13:00:00"),
                ("76561197960278074", "kz_timer", "2026-02-01 13:00:00"),
            ])
            conn.exec_driver_sql(
                "INSERT INTO bot_platform_preferences VALUES "
                "('discord:1', '76561197960278073', 'VNL'), ('discord:2', NULL, 'OVR')"
            )
            for value in ("12345", "STEAM_0:1:6172", "7656119796027807X",
                          "76561197960265728", "76561202255233024", "76561197960278074"):
                with self.subTest(value=value), self.assertRaises(IntegrityError):
                    conn.exec_driver_sql("UPDATE qqbot_users SET steamid=? WHERE qid='1'", (value,))
            with self.assertRaises(IntegrityError):
                conn.exec_driver_sql("UPDATE bot_platform_preferences SET steamid='[U:1:12345]'")

    def test_format_only_rollout_then_full_upgrade_preserves_discord_rows(self):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        from alembic.script import ScriptDirectory

        engine = self.legacy_database()
        cfg = self.migration.Config()
        cfg.set_main_option("script_location", str(ROOT / "src/plugins/gokz/db/migrations"))
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            self.migration.command.upgrade(cfg, "828560602427")
            conn.exec_driver_sql(
                "INSERT INTO bot_platform_preferences VALUES "
                "('discord:1', '12345', 'VNL'), ('discord:2', NULL, 'SKZ')"
            )
            revision = ScriptDirectory.from_config(cfg).get_revision("f9b651d79c8b")
            with Operations.context(MigrationContext.configure(conn)):
                revision.module.migrate_bindings(enforce_unique=False)
            self.assertEqual(conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar(), "828560602427")
            self.assertFalse(inspect(conn).has_table("bot_binding_code_redemption"))
            self.assertFalse(inspect(conn).get_unique_constraints("bot_platform_preferences"))
            with self.assertRaises(IntegrityError):
                conn.exec_driver_sql("UPDATE bot_platform_preferences SET steamid='12345'")
        self.migration.initialize_database(engine)
        with engine.begin() as conn:
            self.assertEqual(conn.exec_driver_sql(
                "SELECT * FROM bot_platform_preferences ORDER BY account_key"
            ).all(), [("discord:1", "76561197960278073", "VNL"), ("discord:2", None, "SKZ")])
            self.assertTrue(inspect(conn).has_table("bot_binding_code_redemption"))
            for table in ("bot_platform_preferences", "qqbot_users"):
                self.assertEqual(len(inspect(conn).get_check_constraints(table)), 1)
                self.assertEqual(len(inspect(conn).get_unique_constraints(table)), 1)

    def test_ambiguous_or_invalid_bindings_abort_without_data_loss(self):
        for value in ("[U:1:12345]", "invalid", "0", "76561199999999999x"):
            engine = self.legacy_database()
            with engine.begin() as conn:
                conn.exec_driver_sql("UPDATE qqbot_users SET steamid = 'STEAM_1:1:6172' WHERE qid = '1'")
                conn.exec_driver_sql("UPDATE qqbot_users SET steamid = ? WHERE qid = '2'", (value,))
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.migration.initialize_database(engine)
            with engine.begin() as conn:
                self.assertEqual(conn.exec_driver_sql(
                    "SELECT steamid FROM qqbot_users ORDER BY qid"
                ).scalars().all(), ["STEAM_1:1:6172", value])
                self.assertFalse(inspect(conn).has_table("bot_binding_code_redemption"))

    def test_failed_migration_rolls_back_and_can_retry(self):
        engine = self.legacy_database()
        original = self.migration.command.upgrade

        def fail_after_rebuild(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("simulated migration failure")

        with patch.object(self.migration.command, "upgrade", fail_after_rebuild):
            with self.assertRaises(RuntimeError):
                self.migration.initialize_database(engine)
        self.assertIn("game", {column["name"] for column in inspect(engine).get_columns("qqbot_users")})
        with engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT count(*) FROM qqbot_users")).scalar(), 2)
        self.migration.initialize_database(engine)
        self.assert_user_schema(engine)

    def assert_user_schema(self, engine):
        self.assertEqual(
            {column["name"] for column in inspect(engine).get_columns("qqbot_users")},
            {"qid", "name", "steamid", "mode", "created_at", "updated_at"},
        )
        with engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT version_num FROM alembic_version")).scalar(), "f9b651d79c8b")

    def assert_binding_insert(self, engine):
        with Session(engine) as session:
            session.add(self.models.User(qid="new", name="New player", steamid="76561198000000003"))
            session.commit()
            user = session.get(self.models.User, "new")
            self.assertEqual(user.mode, "kz_timer")
            user.mode = "VNL"
            session.commit()
            self.assertEqual(session.get(self.models.User, "new").mode, "VNL")
