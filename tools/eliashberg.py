"""RT Lab, public tool (notes/2026-12-11.md). Isotropic linearized Eliashberg Tc from an alpha2F(omega), Matsubara axis (Allen and Dynes 1975 form).
D_n x_n = sum_m A_nm x_m,  A_nm = lam(n-m) + lam(n+m+1) - 2 mu*,  D_n = 2n+1 + lam(0) + 2 sum_{l=1..n} lam(l).
Tc is where the largest generalized eigenvalue of (A, D) reaches 1. mu* cut at omega_c = cut * omega_max.
Units: omega in meV, T in K.
Checks (2026-12-11): Einstein spectra approach the strong-coupling limit Tc = 0.1827 sqrt(lambda) omega_E (ratio 0.985 at
lambda 25, 0.997 at 100); against Alexandria's own Eliashberg Tc (mu* 0.10) on 25 random entries the median ratio is 0.979
(10-90 %: 0.93 to 1.13), after rescaling each stored a2F to its table lambda. Slow at low T: pass lo=20 when Tc is high.
Example:
    import numpy as np; from eliashberg import tc
    w = np.arange(1, 401, 1.0); a = np.exp(-((w - 150) / 3) ** 2); a *= 1.93 / np.sum(2 * a / w)
    tc(w, a, 0.10, lo=20, hi=600)    # about 293 K"""
import numpy as np
from scipy.linalg import eigh
KB = 0.08617333  # meV/K


def lam_l(w, a2f, T, L):
    nu = 2 * np.pi * KB * T * np.arange(L)
    g = a2f * 2 * w * np.gradient(w)
    return (g[None, :] / (w[None, :] ** 2 + nu[:, None] ** 2)).sum(1)


def rho(w, a2f, T, mu, cut=10.0):
    wc = cut * w[a2f > 0].max()
    N = min(max(8, int(wc / (np.pi * KB * T) / 2) + 1), 1500)
    lam = lam_l(w, a2f, T, 2 * N + 1)
    n = np.arange(N)
    A = lam[np.abs(n[:, None] - n[None, :])] + lam[n[:, None] + n[None, :] + 1] - 2 * mu
    D = 2 * n + 1 + lam[0] + 2 * np.concatenate([[0], np.cumsum(lam[1:N])])
    return eigh(A, np.diag(D), eigvals_only=True, subset_by_index=[N - 1, N - 1])[0]


def tc(w, a2f, mu=0.10, cut=10.0, lo=1.0, hi=2000.0):
    """Tc in K; returns 0.0 for Tc below 1 K (not resolved)."""
    w = np.asarray(w, float); a2f = np.clip(np.asarray(a2f, float), 0, None)
    if rho(w, a2f, lo, mu, cut) < 1: return 0.0
    if rho(w, a2f, hi, mu, cut) > 1: return hi
    for _ in range(40):
        m = (lo * hi) ** 0.5
        lo, hi = (m, hi) if rho(w, a2f, m, mu, cut) > 1 else (lo, m)
        if hi / lo < 1.003: break
    return (lo * hi) ** 0.5


def moments(w, a2f):
    dw = np.gradient(w); a2f = np.clip(a2f, 0, None)
    lam = np.sum(2 * a2f / w * dw)
    wlog = np.exp(np.sum(2 * a2f / w * np.log(w) * dw) / lam)
    return lam, wlog / KB
