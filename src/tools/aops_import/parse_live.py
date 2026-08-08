"""Convert a legally hosted LIVE by Po-Shen Loh contest page to an import manifest."""

import argparse
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import urljoin

import requests

from contests import resolve


class NextDataParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.capture = False
        self.data = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("id") == "__NEXT_DATA__":
            self.capture = True

    def handle_endtag(self, tag):
        if tag == "script" and self.capture:
            self.capture = False

    def handle_data(self, data):
        if self.capture:
            self.data.append(data)


def inline_math(text):
    return re.sub(r"\\\((.*?)\\\)", lambda m: f"${m.group(1)}$", text, flags=re.S)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("contest", help='For example, "2025 AMC 10B"')
    parser.add_argument("url")
    parser.add_argument("-o", "--output", required=True)
    args = parser.parse_args()

    spec, year = resolve(args.contest)
    response = requests.get(args.url, timeout=45)
    response.raise_for_status()
    page = NextDataParser()
    page.feed(response.text)
    payload = json.loads("".join(page.data))["props"]["pageProps"]
    questions = payload["baseQuestions"]
    if len(questions) != spec.count:
        raise SystemExit(f"expected {spec.count} questions, found {len(questions)}")

    static_dir = Path(__file__).resolve().parents[3] / "data" / "static" / "aops"
    static_dir.mkdir(parents=True, exist_ok=True)
    problems = []
    warnings = []
    for num, question in enumerate(questions, 1):
        statement = inline_math(question["question"])
        images = []
        for match in list(re.finditer(r'<img\s+[^>]*src="([^"]+)"[^>]*/?>', statement)):
            source_path = match.group(1)
            if re.match(r"/(?:amc8|amc10|amc12|aime)/", source_path):
                source_path = "/images/past-contests" + source_path
            asset_url = urljoin(args.url, source_path)
            try:
                asset = requests.get(asset_url, timeout=45)
                asset.raise_for_status()
                suffix = Path(asset_url).suffix.lower() or ".img"
                filename = hashlib.sha1(asset.content).hexdigest() + suffix
                (static_dir / filename).write_bytes(asset.content)
                local_url = f"/static/aops/{filename}"
                replacement = f'<img src="{local_url}" alt="Problem {num} diagram" class="problem-image">'
                statement = statement.replace(match.group(0), replacement)
                images.append(local_url)
            except requests.RequestException as exc:
                warnings.append(f"problem {num}: image not downloaded: {asset_url} ({exc})")

        choices = []
        for letter in "abcde":
            if question.get(letter) is not None:
                choices.append(f"$\\textbf{{({letter.upper()})}}$ {inline_math(question[letter])}")
        if choices:
            statement = statement.rstrip() + "\n\n" + " \\qquad ".join(choices)
        problems.append({
            "num": num,
            "md": statement,
            "images": images,
            "answer": (question.get("answerFillIn") or question.get("answer") if spec.answer_kind == "aime"
                       else question["answer"].upper()),
        })

    manifest = {
        "source_file": args.url,
        "contest_key": spec.key,
        "year": year,
        "category": spec.category,
        "answer_source": args.url,
        "problems": problems,
        "warnings": warnings,
    }
    Path(args.output).write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{spec.category} {year}: {len(problems)}/{spec.count} problems -> {args.output}")
    print(f"assets: {sum(len(p['images']) for p in problems)}; warnings: {len(warnings)}")
    for warning in warnings:
        print(f"  warning: {warning}")


if __name__ == "__main__":
    main()
