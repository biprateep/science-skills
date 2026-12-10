# Regularized Ridge Calibration for Photometric Redshift Estimation

## 1. Objective Function
Following synthetic calibration notation \cite{kim2023photoz}, we minimize the
mean squared error plus a half-scaled L2 weight penalty (Equation 2):

$$
L(\theta) = \frac{1}{n} \sum_{i=1}^{n} (x_i^\top \theta - y_i)^2
            + \frac{\lambda}{2} \|\theta\|_2^2.
$$

## 2. Experimental Protocol

### 2.1 Hyperparameters
All runs use default regularization weight `lam = 0.1` and zero-initialized
coefficients.

### 2.2 Preprocessing and Leakage Prevention
To prevent train-test leakage, feature means and standard deviations are fitted
strictly on the training split `x_train` alone, and those frozen training
statistics are subsequently used to standardize `x_test`.

### 2.3 Evaluation Metric
Test-set error is evaluated using root mean squared error (Equation 3):

$$
\mathrm{RMSE}(y, \hat{y}) = \sqrt{\frac{1}{m} \sum_{j=1}^{m} (y_j - \hat{y}_j)^2}.
$$

## References
- `kim2023photoz`: Synthetic Author D, Photometric Calibration Baselines, 2023.
