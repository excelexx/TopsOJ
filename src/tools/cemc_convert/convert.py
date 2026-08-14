"""Convert CEMC problems from whole-page images to LaTeX, in bulk.

Resumable: every problem's outcome is checkpointed, so a run that is stopped or
that dies partway can be restarted and picks up where it left off. Nothing is
written to `src/metadata` until a problem passes validation, so a failure leaves
the existing image-based description in place rather than a half-converted one.

  python -m cemc_convert.convert --contest pascal --limit 50
  python -m cemc_convert.convert --contest pascal            # the rest
"""

import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

from . import build, figures, transcribe

LEGACY_CHECKPOINT = build.REPO_ROOT / 'backups' / 'cemc-convert-progress.json'


def checkpoint_path(contest):
    """One checkpoint per contest, so runs can proceed in parallel.

    A single shared file would be read-modify-written by every process after
    every problem, and concurrent contests would silently drop each other's
    progress.
    """
    return build.REPO_ROOT / 'backups' / f'cemc-convert-{contest}.json'


MODEL = 'claude-opus-5'


def already_converted(problem_id):
    """True once description.md no longer leads with the whole-page image."""
    path = build.METADATA_ROOT / problem_id / 'description.md'
    if not path.exists():
        return False
    head = path.read_text(encoding='utf-8').lstrip()
    return not re.match(
        r'<img[^>]*src="[^"]*/\d{4}/%s\.png"' % re.escape(problem_id), head
    )


def load_checkpoint(contest):
    path = checkpoint_path(contest)
    if path.exists():
        return json.loads(path.read_text())
    # Runs made before the per-contest split share one file; read it so an
    # earlier partial run is not repeated.
    if LEGACY_CHECKPOINT.exists():
        legacy = json.loads(LEGACY_CHECKPOINT.read_text())
        return {k: v for k, v in legacy.items() if f'_{contest}_' in k}
    return {}


def save_checkpoint(contest, state):
    path = checkpoint_path(contest)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1))


def assemble(problem_id, result):
    """Turn a transcription into finished statement markdown.

    Raster figures are cropped here, after the model has said how many it needs
    and where they go, so the crop count and the [[FIGn]] markers agree.
    """
    statement = (result.get('statement') or '').strip()
    markers = sorted(set(re.findall(r'\[\[FIG(\d+)\]\]', statement)), key=int)

    if markers:
        page = str(build.page_image(problem_id))
        boxes = figures.detect_figures(page)
        if len(boxes) < len(markers):
            raise ValueError(
                f'{len(markers)} figure marker(s) but the detector '
                f'found {len(boxes)} region(s)'
            )
        destinations = [build.crop_path(problem_id, i + 1) for i in range(len(markers))]
        figures.crop_figures(page, boxes[: len(markers)], destinations)
        for index, marker in enumerate(markers):
            statement = statement.replace(
                f'[[FIG{marker}]]', f'<img src="{build.crop_url(problem_id, index + 1)}">'
            )

    choices = result.get('choices') or []
    blocks = [statement]
    if choices:
        blocks.append(build.render_choices(choices))
    return '\n\n'.join(b for b in blocks if b.strip())


def convert_one(api, problem_id, answer, dry_run=False):
    result, usage = transcribe.transcribe(api, MODEL, str(build.page_image(problem_id)))
    statement = assemble(problem_id, result)

    issues = build.check_katex(statement)
    issues += build.check_structure(problem_id, statement, expected_answer=answer)
    if issues:
        raise ValueError('; '.join(issues))

    build.write_problem(problem_id, statement, dry_run=dry_run)
    return {
        'figure_kind': result.get('figure_kind'),
        'choices': len(result.get('choices') or []),
        'usage': {
            'input': usage.input_tokens,
            'output': usage.output_tokens,
            'cache_read': getattr(usage, 'cache_read_input_tokens', 0) or 0,
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        '--contest',
        required=True,
        choices=['pascal', 'cayley', 'fermat', 'gauss7', 'gauss8'],
    )
    parser.add_argument('--limit', type=int, default=None)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument(
        '--only',
        nargs='+',
        metavar='PROBLEM_ID',
        help='reconvert these problem ids even if already converted; use to '
        'retry the handful a guard rejected',
    )
    args = parser.parse_args()

    everything = sorted(
        d
        for d in build.METADATA_ROOT.iterdir()
        if re.match(rf'\d\d_{args.contest}_p\d\d$', d.name)
    )
    state = load_checkpoint(args.contest)
    if args.only:
        # Retrying named problems: the point is to redo work already on disk,
        # so the already-converted and checkpoint filters must not apply.
        todo = list(args.only)
    else:
        todo = [
            d.name
            for d in everything
            if not already_converted(d.name)
            and state.get(d.name, {}).get('ok') is not True
        ]
    todo_all = list(todo)
    if args.limit:
        todo = todo[: args.limit]

    print(
        f'{args.contest}: {len(everything)} total, {len(todo_all)} still to '
        f'convert, running {len(todo)} this pass',
        flush=True,
    )

    database = sqlite3.connect(build.REPO_ROOT / 'src' / 'database.db')
    api = transcribe.client()
    ok = failed = 0
    started = time.time()

    for index, problem_id in enumerate(todo, 1):
        row = database.execute(
            'select flag from problems where id=?', (problem_id,)
        ).fetchone()
        answer = row[0] if row else None
        try:
            info = convert_one(api, problem_id, answer, dry_run=args.dry_run)
            # A dry run writes nothing, so it must not mark the problem done —
            # otherwise the real run would skip it.
            if not args.dry_run:
                state[problem_id] = {'ok': True, **info}
            ok += 1
            mark = 'ok '
        except Exception as exc:
            state[problem_id] = {
                'ok': False,
                'error': f'{type(exc).__name__}: {exc}'[:300],
            }
            failed += 1
            mark = 'FAIL'
        save_checkpoint(args.contest, state)
        if mark == 'FAIL' or index % 10 == 0 or index == len(todo):
            rate = (time.time() - started) / index
            print(
                f'  [{index}/{len(todo)}] {mark} {problem_id} '
                f'({ok} ok, {failed} failed, {rate:.1f}s/problem)',
                flush=True,
            )
            if mark == 'FAIL':
                print(f'        {state[problem_id]["error"]}', flush=True)

    print(
        f'\ndone: {ok} converted, {failed} failed. checkpoint -> {checkpoint_path(args.contest)}',
        flush=True,
    )


if __name__ == '__main__':
    main()
