import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()      # нужно для .exe: рабочие процессы расчёта раскладки
    from catnesting.gui.main_window import run
    sys.exit(run())
