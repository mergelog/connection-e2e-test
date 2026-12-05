#!/usr/bin/env python3
"""Plot saved benchmark summaries; optional dependency: matplotlib==3.11.2."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path,
                        default=Path(__file__).resolve().parents[1] / 'docs/benchmarks/2026-12-06')
    args = parser.parse_args()
    datasets = []
    for folder, title in [('local', 'Local WSL2'), ('ci', 'GitHub Actions')]:
        path = args.data_dir / folder / 'summary.json'
        if not path.exists():
            continue
        summary = json.loads(path.read_text())
        environment_path = next((args.data_dir / folder).glob('environment*.json'))
        environment = json.loads(environment_path.read_text())
        datasets.append((f"{title} ({environment['cpu_affinity_count']} logical CPUs)", summary))
    if not datasets:
        parser.error('no saved benchmark summaries found')
    plt.rcParams.update({'font.size': 10, 'svg.hashsalt': 'e2e-worker-benchmark'})
    figure, axes = plt.subplots(1, len(datasets), figsize=(6.4*len(datasets), 4.6),
                                squeeze=False, layout='constrained')
    for axis, (title, summary) in zip(axes[0], datasets):
        counts = sorted(int(key) for key in summary['workers'])
        for metric, label, color in [('total_seconds', 'Full stack total', '#2563eb'),
                                      ('pytest_seconds', 'pytest', '#ea580c')]:
            values = [summary['workers'][str(count)][metric] for count in counts]
            medians = [value['median'] for value in values]
            bounds = [[value['median']-value['min'] for value in values],
                      [value['max']-value['median'] for value in values]]
            axis.errorbar(counts, medians, yerr=bounds, label=label, color=color,
                          marker='o', markersize=5, linewidth=1.8, capsize=3)
        axis.set(title=title, xlabel='Parallel workers', ylabel='Elapsed seconds', xticks=counts)
        axis.set_ylim(bottom=0)
        axis.grid(axis='y', color='#e2e8f0')
        axis.spines[['top', 'right']].set_visible(False)
        axis.legend(frameon=False)
    figure.suptitle('E2E worker benchmark: 50 tests, 3 runs per worker', fontsize=13)
    figure.supxlabel('Points: median. Error bars: min/max. Installation and warmup excluded.', fontsize=9)
    for extension in ('png', 'svg'):
        path = args.data_dir / f'worker-counts.{extension}'
        figure.savefig(path, dpi=180, facecolor='white', metadata={'Creator': 'plot_worker_benchmark.py'})
        if extension == 'svg':
            path.write_text('\n'.join(line.rstrip() for line in path.read_text().splitlines()) + '\n')
        print(path)
    plt.close(figure)


if __name__ == '__main__':
    main()
