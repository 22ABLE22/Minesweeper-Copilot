"""Independent board enumeration: no production constraint helpers in the oracle."""
import unittest
from collections import defaultdict
from itertools import combinations, product
from unittest.mock import patch

import numpy as np

from minesweeper_copilot import solver


def visible_boards(rows, cols, counts, expanded=False):
    cells = set(product(range(rows), range(cols)))
    neighbours = {
        (r, c): {(i, j) for i, j in cells if max(abs(i-r), abs(j-c)) == 1}
        for r, c in cells
    }
    layouts = defaultdict(list)
    for count in counts:
        for layout in combinations(cells, count):
            mines = set(layout)
            clear = cells - mines
            digits = {p: len(neighbours[p] & mines) for p in clear}
            for n in range(1, len(clear) + 1):
                for opened in combinations(clear, n):
                    if expanded and any(not digits[p] and neighbours[p].difference(opened)
                                        for p in opened):
                        continue
                    for k in range(count + 1):
                        for flags in combinations(mines, k):
                            if n + k == len(cells):
                                continue
                            key = tuple(digits[p] if p in opened else -1 if p in flags else -2
                                        for p in sorted(cells))
                            layouts[key].append(mines)
    for key, solutions in layouts.items():
        yield np.array(key).reshape(rows, cols), solutions


class SolverTest(unittest.TestCase):
    def test_global_excludes_local_mine(self):
        board = np.array([[-2, -2, 1], [2, -2, -2], [-2, -2, -2]])
        p = solver.solve_prob(board, 2)
        np.testing.assert_allclose(p, [[1/3, .5, 0], [0, .5, 0], [1/3, 1/3, 0]])
        self.assertEqual(solver.forced_moves(board), (set(), set()))

    def test_two_mine_probabilities(self):
        checked = 0
        for board, layouts in visible_boards(3, 3, [2], expanded=True):
            p = solver.solve_prob(board, 2)
            self.assertIsNotNone(p, board)
            unknown = set(zip(*np.where(board == -2)))
            for cell in unknown:
                expected = sum(cell in layout for layout in layouts) / len(layouts)
                self.assertAlmostEqual(p[cell], expected, places=10, msg=board)
            safe, mines = solver.forced_moves(board)
            self.assertLessEqual(safe, unknown - set.union(*layouts))
            self.assertLessEqual(mines, unknown & set.intersection(*layouts))
            checked += 1
        self.assertEqual(checked, 7525)

    def test_local_moves_all_mine_counts(self):
        for board, layouts in visible_boards(2, 3, range(6)):
            unknown = set(zip(*np.where(board == -2)))
            expected = unknown - set.union(*layouts), unknown & set.intersection(*layouts)
            self.assertEqual(solver.forced_moves(board), expected, board)
            self.assertEqual(solver.forced_safe(board), expected[0])

    def test_no_proof_on_invalid_or_contradictory_inputs(self):
        for values in ([0, -2, 1], [0, -1, -2], [2, -2], [9, -2], [-2, 10]):
            board = np.array([values])
            self.assertIsNone(solver.forced_moves(board))
            self.assertIsNone(solver.forced_safe(board))
            info = {}
            self.assertIsNone(solver.solve_prob(board, 1, info))
            self.assertEqual(info['reason'], 'infeasible')
            self.assertIsNone(solver.hint(board, total_mines=1)[0])

    def test_budget_exhaustion(self):
        board = np.array([[1, -2]])
        with patch.object(solver, 'DP_TIME_LIMIT', -1):
            self.assertIsNone(solver.forced_moves(board))
        with patch.object(solver, 'CAP_SOLS', 0):
            info = {}
            self.assertIsNone(solver.solve_prob(board, 1, info))
            self.assertEqual(info['reason'], 'too_hard')
