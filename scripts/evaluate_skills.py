"""Run the real NVIDIA keyless evaluator; no installation or model calls."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess


def main(argv=None):
    repo = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evaluator', type=Path, required=True, help='Existing skillevaluator executable')
    parser.add_argument('--gitleaks', type=Path, help='Optional existing Gitleaks executable')
    parser.add_argument('--private', action='store_true', help='Evaluate ignored private skill copies')
    parser.add_argument('--skill', help='Evaluate one canonical skill folder instead of the collection')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--upstream-revision', help='Known evaluator source revision; omitted means unrecorded')
    args = parser.parse_args(argv)
    executable = args.evaluator.resolve(strict=True)
    target = repo / ('userdata/knowledge/skills' if args.private else 'skills')
    if args.skill:
        selected = (target / args.skill).resolve()
        if not selected.is_relative_to(target.resolve()) or not (selected / 'SKILL.md').is_file():
            parser.error('--skill must name an existing skill folder in the selected collection')
        target = selected
    output = (args.output or repo / 'userdata/knowledge/evaluation' / ('recheck-private' if args.private else 'recheck-public')).resolve()
    output.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    if args.gitleaks:
        gitleaks = args.gitleaks.resolve(strict=True)
        env['PATH'] = str(gitleaks.parent) + os.pathsep + env.get('PATH', '')
    command = [str(executable), 'validate', str(target), '--tiers', '1', '--no-llm', '--workers', '2',
               '--checks', 'schema,quality,version,pii,license,unicode,lint,security,code-integrity,harness',
               '--harness', 'codex', '-r', 'json', '-o', str(output)]
    version = subprocess.run([str(executable), '--version'], capture_output=True, text=True, env=env, check=True).stdout.strip()
    with (output / 'run.log').open('w', encoding='utf-8') as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env, timeout=900, check=False)
    record = {'started_from': 'scripts/evaluate_skills.py', 'finished_at': datetime.now(timezone.utc).isoformat(),
              'evaluator_version': version, 'upstream_repository': 'https://github.com/NVIDIA/SkillEvaluator',
              'upstream_revision': args.upstream_revision, 'command': command, 'exit_code': result.returncode,
              'model_calls': False, 'tier2': 'not_run', 'tier3': 'not_run',
              'limitations': 'Static checks do not measure agent behavior or skill lift. Optional Semgrep is not provisioned. No dependency audit is selected for these instruction-only skills.'}
    (output / 'run-record.json').write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'exit_code': result.returncode, 'report_directory': str(output), 'version': version}, indent=2))
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
