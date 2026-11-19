from app.assets import _snapshot_option_value
from app.database_models import ContentOption


def test_snapshot_label_uses_current_option_then_saved_text() -> None:
    option = ContentOption(
        id=7,
        user_id="default",
        option_type="asset_class",
        value="货基(交易日到账)",
    )
    options = {7: option}
    saved = "货基（交易日到账）"

    assert _snapshot_option_value(options, 7, "asset_class", saved) == option.value
    assert _snapshot_option_value(options, 8, "asset_class", saved) == saved
    assert _snapshot_option_value(options, 7, "asset_category", saved) == saved
