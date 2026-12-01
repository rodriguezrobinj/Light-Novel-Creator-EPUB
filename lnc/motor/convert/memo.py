"""Memoización con cachés accesibles para transferirlas entre procesos."""

import functools


MEMO_SIZE = 50000  # resultados por función de _memo: de sobra para varios libros


def _memo(fn):
    """Como functools.lru_cache de un argumento, con su dict a la vista (.cache): el proceso de trabajo se lo
    pasa a la ventana. Lleno, se vacía entero: más simple que llevar el orden de uso."""
    cache = {}

    @functools.wraps(fn)
    def memo(arg):
        try:
            return cache[arg]
        except KeyError:
            pass
        if len(cache) >= MEMO_SIZE:
            cache.clear()
        cache[arg] = value = fn(arg)
        return value

    memo.cache = cache
    return memo


