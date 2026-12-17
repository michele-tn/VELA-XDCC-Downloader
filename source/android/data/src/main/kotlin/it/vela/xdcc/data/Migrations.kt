package it.vela.xdcc.data

import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase

/** Versioned migrations (CONTRACTS §3). SQL identical to the schema exported by Room. */
object Migrations {
    val M1_2 = object : Migration(1, 2) {
        override fun migrate(db: SupportSQLiteDatabase) {
            V2_SQL.forEach(db::execSQL)
        }
    }

    val M2_3 = object : Migration(2, 3) {
        override fun migrate(db: SupportSQLiteDatabase) {
            V3_SQL.forEach(db::execSQL)
        }
    }

    /** v3 (M6): no existing table rewritten; packs stay unchanged (negative profile_id for feeds). */
    internal val V3_SQL: List<String> = listOf(
        "ALTER TABLE `server_profiles` ADD COLUMN `origin` TEXT NOT NULL DEFAULT 'USER'",
        "CREATE TABLE IF NOT EXISTS `directory_networks` (`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, `name` TEXT NOT NULL, `host` TEXT NOT NULL, `host_key` TEXT NOT NULL, `port` INTEGER NOT NULL, `tls` INTEGER NOT NULL, `origin` TEXT NOT NULL, `profile_id` INTEGER, `excluded` INTEGER NOT NULL, `last_list_at` INTEGER, `created_at` INTEGER NOT NULL)",
        "CREATE UNIQUE INDEX IF NOT EXISTS `index_directory_networks_host_key` ON `directory_networks` (`host_key`)",
        "CREATE INDEX IF NOT EXISTS `index_directory_networks_profile_id` ON `directory_networks` (`profile_id`)",
        "CREATE TABLE IF NOT EXISTS `directory_channels` (`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, `network_id` INTEGER NOT NULL, `name` TEXT NOT NULL, `name_key` TEXT NOT NULL, `topic` TEXT, `users` INTEGER, `origin` TEXT NOT NULL, `favorite` INTEGER NOT NULL, `excluded` INTEGER NOT NULL, `removed_at` INTEGER, `updated_at` INTEGER NOT NULL)",
        "CREATE UNIQUE INDEX IF NOT EXISTS `index_directory_channels_network_id_name_key` ON `directory_channels` (`network_id`, `name_key`)",
        "CREATE TABLE IF NOT EXISTS `global_sources` (`source_id` INTEGER NOT NULL, `manifest_url` TEXT NOT NULL, `publisher` TEXT, `homepage` TEXT, `state` TEXT NOT NULL, `installed_version` INTEGER, `etag` TEXT, `last_modified` TEXT, `last_check_at` INTEGER, `next_check_at` INTEGER, `error_count` INTEGER NOT NULL, `bytes_last` INTEGER NOT NULL, `bytes_month` INTEGER NOT NULL, `month_key` TEXT NOT NULL, `month_started_at` INTEGER, `last_error` TEXT, PRIMARY KEY(`source_id`))",
    )

    internal val V2_SQL: List<String> = listOf(
        "CREATE TABLE IF NOT EXISTS `sources` (`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, `kind` TEXT NOT NULL, `profile_id` INTEGER NOT NULL, `network` TEXT NOT NULL, `channel` TEXT NOT NULL, `bot` TEXT NOT NULL, `url` TEXT NOT NULL, `label` TEXT NOT NULL, `enabled` INTEGER NOT NULL, `created_at` INTEGER NOT NULL, `last_attempt_at` INTEGER, `last_success_at` INTEGER, `last_error` TEXT, `pack_count` INTEGER NOT NULL)",
        "CREATE TABLE IF NOT EXISTS `packs` (`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, `source_id` INTEGER NOT NULL, `profile_id` INTEGER NOT NULL, `network` TEXT NOT NULL, `channel` TEXT NOT NULL, `bot` TEXT NOT NULL, `bot_key` TEXT NOT NULL, `pack_number` INTEGER NOT NULL, `name` TEXT NOT NULL, `norm_name` TEXT NOT NULL, `size_bytes` INTEGER, `gets` INTEGER, `type` TEXT NOT NULL, `quality` TEXT, `languages` TEXT NOT NULL, `first_seen_at` INTEGER NOT NULL, `last_seen_at` INTEGER NOT NULL)",
        "CREATE UNIQUE INDEX IF NOT EXISTS `index_packs_profile_id_channel_bot_key_pack_number` ON `packs` (`profile_id`, `channel`, `bot_key`, `pack_number`)",
        "CREATE INDEX IF NOT EXISTS `index_packs_source_id` ON `packs` (`source_id`)",
        "CREATE INDEX IF NOT EXISTS `index_packs_last_seen_at` ON `packs` (`last_seen_at`)",
        "CREATE VIRTUAL TABLE IF NOT EXISTS `packs_fts` USING FTS4(`name` TEXT NOT NULL, tokenize=unicode61, content=`packs`)",
        "CREATE TRIGGER IF NOT EXISTS room_fts_content_sync_packs_fts_BEFORE_UPDATE BEFORE UPDATE ON `packs` BEGIN DELETE FROM `packs_fts` WHERE `docid`=OLD.`rowid`; END",
        "CREATE TRIGGER IF NOT EXISTS room_fts_content_sync_packs_fts_BEFORE_DELETE BEFORE DELETE ON `packs` BEGIN DELETE FROM `packs_fts` WHERE `docid`=OLD.`rowid`; END",
        "CREATE TRIGGER IF NOT EXISTS room_fts_content_sync_packs_fts_AFTER_UPDATE AFTER UPDATE ON `packs` BEGIN INSERT INTO `packs_fts`(`docid`, `name`) VALUES (NEW.`rowid`, NEW.`name`); END",
        "CREATE TRIGGER IF NOT EXISTS room_fts_content_sync_packs_fts_AFTER_INSERT AFTER INSERT ON `packs` BEGIN INSERT INTO `packs_fts`(`docid`, `name`) VALUES (NEW.`rowid`, NEW.`name`); END",
        "CREATE TABLE IF NOT EXISTS `downloads` (`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, `network_id` TEXT NOT NULL, `server_name` TEXT NOT NULL, `channel` TEXT, `bot` TEXT NOT NULL, `pack` INTEGER NOT NULL, `listed_name` TEXT, `listed_size` INTEGER, `state` TEXT NOT NULL, `file_name` TEXT, `size` INTEGER, `offset` INTEGER NOT NULL, `queue_position` INTEGER, `error_code` TEXT, `error_detail` TEXT, `attempts` INTEGER NOT NULL, `created_at` INTEGER NOT NULL, `updated_at` INTEGER NOT NULL, `result_ref` TEXT)",
        "CREATE INDEX IF NOT EXISTS `index_downloads_state` ON `downloads` (`state`)",
        "CREATE TABLE IF NOT EXISTS `download_log` (`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, `download_id` INTEGER NOT NULL, `from_state` TEXT NOT NULL, `event` TEXT NOT NULL, `to_state` TEXT, `at_ms` INTEGER NOT NULL, `note` TEXT)",
        "CREATE INDEX IF NOT EXISTS `index_download_log_download_id` ON `download_log` (`download_id`)",
    )
}
