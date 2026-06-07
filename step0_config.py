import os
from typing import Iterable, Mapping, Any, Sequence

import pandas as pd

__all__ = ["generate_config_file"]


def _normalize_rows(data: Iterable[Mapping[str, Any]]) -> Sequence[Mapping[str, Any]]:
    """
    Ensure the incoming data is a concrete sequence of dict-like rows.

    The GUI is expected to pass a list of dictionaries where keys match the
    column labels shown to the user (e.g. "chip", "treatment", ...).
    """
    if data is None:
        return []
    if isinstance(data, list):
        return data
    return list(data)


def generate_config_file(data: Iterable[Mapping[str, Any]], file_path: str) -> str:
    """
    Convert tabular configuration data into a Pandas DataFrame and export it.

    Parameters
    ----------
    data:
        Iterable of dict-like row records. Each record should contain the same
        keys, corresponding to the configuration columns:
        - "chip"
        - "treatment"
        - "positions per chip"
        - "frames per position"
        - "time interval (min)"
        - "first time point"

    file_path:
        Destination path chosen by the user. The file extension determines the
        output format (.csv or .xlsx).

    Returns
    -------
    str
        The absolute path to the written configuration file.
    """
    rows = _normalize_rows(data)
    if not rows:
        raise ValueError("No configuration rows were provided.")

    if not file_path:
        raise ValueError("No output file path was provided.")

    # Build DataFrame from the provided rows
    df = pd.DataFrame(rows)

    # Decide on output format based on the file extension
    _, ext = os.path.splitext(file_path)
    ext = ext.lower()

    if ext == ".csv":
        df.to_csv(file_path, index=False)
    elif ext in (".xlsx", ".xls"):
        df.to_excel(file_path, index=False)
    else:
        raise ValueError(
            f"Unsupported file extension '{ext}'. Please use .csv or .xlsx."
        )

    return os.path.abspath(file_path)

