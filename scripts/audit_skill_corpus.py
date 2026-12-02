"""Compare bundled skill wording to the private local corpus without network access."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re


def tokens(text):
    return re.findall(r'[a-z0-9]+', text.casefold())


def audit(repo, data_dir, lengths=(8, 12, 20)):
    files = sorted((repo / 'skills').glob('*/SKILL.md'))
    public = [(path.parent.name, tokens(path.read_text(encoding='utf-8'))) for path in files]
    index = json.loads((data_dir / 'knowledge' / 'index.json').read_text(encoding='utf-8'))
    private = [(doc['id'], doc['sha256'], tokens(doc['text'])) for doc in index['documents'] if doc['text']]
    results = {}
    for length in lengths:
        phrases = defaultdict(list)
        for name, words in public:
            for offset in range(len(words) - length + 1):
                phrases[tuple(words[offset:offset + length])].append((name, offset))
        matches = []
        for identity, digest, words in private:
            for offset in range(len(words) - length + 1):
                for name, public_offset in phrases.get(tuple(words[offset:offset + length]), []):
                    matches.append({'skill': name, 'source_id': identity, 'source_sha256': digest,
                                    'private_word_offset': offset, 'public_word_offset': public_offset})
        results[str(length)] = {'matching_occurrences': len(matches), 'matches': matches[:100],
                                'detail_limit': 100, 'text_excerpts_in_report': False}
    return {'version': 1, 'method': 'Exact contiguous normalized word n-grams; punctuation/case ignored.',
            'generated_at': datetime.now(timezone.utc).isoformat(), 'public_skills': len(public),
            'private_text_documents': len(private), 'private_words': sum(len(words) for _, _, words in private),
            'public_words': sum(len(words) for _, words in public), 'results': results,
            'public_skill_sha256': {path.parent.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files},
            'limitations': 'Detects copied phrases, not semantic paraphrase or legal ownership. Private content remains local; no provider was called.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    repo = Path(__file__).resolve().parents[1]
    parser.add_argument('--data-dir', type=Path, default=repo / 'userdata')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = audit(repo, args.data_dir)
    output = args.output or args.data_dir / 'knowledge' / 'evaluation' / 'corpus-audit.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'public_skills': result['public_skills'], 'private_text_documents': result['private_text_documents'],
                      'private_words': result['private_words'], 'matches': {k: v['matching_occurrences'] for k, v in result['results'].items()}}, indent=2))


if __name__ == '__main__':
    main()
