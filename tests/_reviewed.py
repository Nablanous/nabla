"""검토한 이름을 하나씩 적어 둔 목록과 실제 등록을 맞댄다."""


def assert_reviewed(actual, reviewed, where: str) -> None:
    names = sorted(actual)
    assert names, f"No entries found for {where}"
    assert reviewed == sorted(set(reviewed)), f"Sort {where} and remove duplicates"
    assert names == reviewed, (
        f"Review changes and update {where}. "
        f"Added {sorted(set(names) - set(reviewed))}, removed {sorted(set(reviewed) - set(names))}"
    )
