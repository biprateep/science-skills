"""Synthetic companion implementation for code-seam evaluation fixture."""

from __future__ import annotations

from collections.abc import Sequence
import math


def compute_loss(
    x_mat: Sequence[Sequence[float]],
    y_vec: Sequence[float],
    theta: Sequence[float],
    lam: float = 0.1,
) -> float:
    """Computes empirical loss with L2 penalty (planted missing 1/2 factor).

    Args:
        x_mat: Feature matrix of shape (n_samples, n_features).
        y_vec: Target vector of shape (n_samples,).
        theta: Parameter vector of shape (n_features,).
        lam: Regularization strength.

    Returns:
        Scalar objective value.
    """
    n_samples = len(y_vec)
    squared_errors = 0.0
    for row, target in zip(x_mat, y_vec):
        prediction = sum(feat * weight for feat, weight in zip(row, theta))
        diff = prediction - target
        squared_errors += diff * diff
    mse = squared_errors / n_samples
    reg_term = lam * sum(weight * weight for weight in theta)
    return mse + reg_term


def preprocess_splits(
    x_train: Sequence[Sequence[float]],
    x_test: Sequence[Sequence[float]],
) -> tuple[list[list[float]], list[list[float]]]:
    """Standardizes splits (planted train+test statistics leakage).

    Args:
        x_train: Training feature rows.
        x_test: Test feature rows.

    Returns:
        Standardized (train_rows, test_rows) tuple.
    """
    x_all = list(x_train) + list(x_test)
    n_features = len(x_all[0])
    means = [
        sum(row[col] for row in x_all) / len(x_all) for col in range(n_features)
    ]
    stds = [
        math.sqrt(
            sum((row[col] - means[col]) ** 2 for row in x_all) / len(x_all)
        )
        or 1.0
        for col in range(n_features)
    ]
    norm_train = [
        [(row[col] - means[col]) / stds[col] for col in range(n_features)]
        for row in x_train
    ]
    norm_test = [
        [(row[col] - means[col]) / stds[col] for col in range(n_features)]
        for row in x_test
    ]
    return norm_train, norm_test


def compute_rmse(
    y_true: Sequence[float],
    y_pred: Sequence[float],
) -> float:
    """Computes root mean squared error matching Equation (3).

    Args:
        y_true: Ground-truth targets.
        y_pred: Model predictions.

    Returns:
        Root mean squared error.
    """
    n_items = len(y_true)
    mse = sum((obs - pred) ** 2 for obs, pred in zip(y_true, y_pred)) / n_items
    return math.sqrt(mse)
