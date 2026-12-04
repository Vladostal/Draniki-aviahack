"""CNC-Plan: мультиагентная система техпроцесса (Команда 3)."""
import os

# Детерминизм и устойчивость BLAS на Windows: один поток, ставим до импорта numpy.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
