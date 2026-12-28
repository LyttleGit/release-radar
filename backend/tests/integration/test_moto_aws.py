"""Moto-backed AWS DynamoDB & SSM integration tests (executed in CI when moto is installed)."""

from __future__ import annotations

import unittest

try:
    import boto3
    from moto import mock_aws

    HAS_MOTO = True
except ImportError:
    HAS_MOTO = False

from release_radar.common.ssm import SsmSecretStore
from release_radar.db.models import CanonicalRelease
from release_radar.db.repository import ReleaseRadarRepository, SyncLockConflictError


@unittest.skipUnless(HAS_MOTO, "moto/boto3 not installed in offline sandbox; runs in GitHub CI")
class MotoAwsIntegrationTests(unittest.TestCase):
    def test_real_dynamodb_single_table_gsis_and_ssm_with_moto(self) -> None:
        with mock_aws():
            ddb = boto3.client("dynamodb", region_name="eu-west-2")
            ddb.create_table(
                TableName="release-radar-test",
                BillingMode="PAY_PER_REQUEST",
                KeySchema=[
                    {"AttributeName": "PK", "KeyType": "HASH"},
                    {"AttributeName": "SK", "KeyType": "RANGE"},
                ],
                AttributeDefinitions=[
                    {"AttributeName": "PK", "AttributeType": "S"},
                    {"AttributeName": "SK", "AttributeType": "S"},
                    {"AttributeName": "GSI1PK", "AttributeType": "S"},
                    {"AttributeName": "GSI1SK", "AttributeType": "S"},
                    {"AttributeName": "GSI2PK", "AttributeType": "S"},
                    {"AttributeName": "GSI2SK", "AttributeType": "S"},
                ],
                GlobalSecondaryIndexes=[
                    {
                        "IndexName": "GSI1",
                        "KeySchema": [
                            {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                            {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                        ],
                        "Projection": {"ProjectionType": "ALL"},
                    },
                    {
                        "IndexName": "GSI2",
                        "KeySchema": [
                            {"AttributeName": "GSI2PK", "KeyType": "HASH"},
                            {"AttributeName": "GSI2SK", "KeyType": "RANGE"},
                        ],
                        "Projection": {"ProjectionType": "ALL"},
                    },
                ],
            )

            repo = ReleaseRadarRepository(
                "release-radar-test", region_name="eu-west-2", ddb_client=ddb
            )
            uid = "user-moto-1"
            rel = CanonicalRelease(
                category="MUSIC",
                canonical_id="M_moto1234567890ab",
                release_subtype="EP",
                title="Subsurface",
                subtitle="Overmono",
                parent_ref="ARTIST#SPOTIFY#01Pn",
                release_date="2027-01-02",
                date_precision="DAY",
                sources=["Spotify", "MusicBrainz"],
                source_refs={"Spotify": {"id": "1", "url": "https://open.spotify.com/album/1"}},
            )
            repo.upsert_release(uid, rel)
            repo.update_release_user_state(
                uid, "MUSIC", "M_moto1234567890ab", is_seen=True
            )
            # Re-upsert preserves is_seen=True
            repo.upsert_release(uid, rel)

            all_feed = repo.query_timeline(uid, floor_sort_date="2026-12-14", category="ALL")
            self.assertEqual(len(all_feed), 1)
            self.assertTrue(all_feed[0].is_seen)

            music_feed = repo.query_timeline(
                uid, floor_sort_date="2026-12-14", category="MUSIC"
            )
            self.assertEqual(len(music_feed), 1)

            # Distributed lock check
            repo.acquire_sync_lock(uid, run_id="run_1", trigger="MANUAL", now_epoch=1000)
            with self.assertRaises(SyncLockConflictError):
                repo.acquire_sync_lock(uid, run_id="run_2", trigger="MANUAL", now_epoch=1010)

            ssm = boto3.client("ssm", region_name="eu-west-2")
            ssm.put_parameter(
                Name="/release-radar/test/tmdb/api_read_token",
                Value="real_moto_secret",
                Type="SecureString",
            )
            store = SsmSecretStore(
                "/release-radar/test", region_name="eu-west-2", ssm_client=ssm
            )
            self.assertEqual(store.get_secret("tmdb/api_read_token"), "real_moto_secret")


if __name__ == "__main__":
    unittest.main()
