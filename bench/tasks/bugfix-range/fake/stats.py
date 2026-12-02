"""Small statistics helpers."""


def mean(values):
    if not values:
        raise ValueError("mean of an empty list")
    return sum(values) / len(values)


def moving_average(values, window):
    """Average of each run of ``window`` consecutive values."""
    if window < 1:
        raise ValueError("window must be at least 1")
    result = []
    for start in range(len(values) - window + 1):
        result.append(mean(values[start:start + window]))
    return result
