from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "static/offline-work-v2.js").read_text()


def test_short_waiting_shows_live_remaining_time():
    assert '"Time remaining: "' in JS
    assert '"Waiting time elapsed"' in JS
    assert 'Date.now()' in JS


def test_observation_photo_preview_is_mime_restricted():
    assert 'data:image\\/(?:jpeg|png|webp);base64,' in JS
    assert 'Saved vehicle observation photo evidence' in JS
    assert 'Show Photo Evidence' in JS


def test_police_submission_is_not_falsely_claimed():
    assert 'SYNC PENDING — NOT SUBMITTED TO DUBAI POLICE' in JS


def test_patch_preserves_permission_gates():
    # V41: observation gate is ipsCanObserve(role, featurePermission)
    assert 'ipsCanObserve(config().role, featurePermission)' in JS
    assert 'featurePermission("operate")' in JS
