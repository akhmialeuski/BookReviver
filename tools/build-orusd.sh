#!/usr/bin/env bash
# Build orusd.traineddata, the trained data Recognition reads the Russian spelling before 1918 with.
#
# The recipe is the one of https://github.com/slavenica/ru-petr1708-OCR (tools/build_orusd.sh): the network, the
# characters and the recoder of orus from iskra_ocr byte for byte, a word dictionary compiled from the forms of the
# Hunspell dictionary ru_petr1708 that orus can write, and the punctuation and number patterns of the best Russian model
# compiled again for the characters of orus. Every input is pinned by its revision and its SHA-256 digest.
#
# Needs the training tools of Tesseract (combine_tessdata, wordlist2dawg, dawg2wordlist), which the package
# tesseract-ocr holds on Debian and Ubuntu. Writes orusd.traineddata into the directory given, or the current one, and
# prints its digest, which src/bookreviver/plugins/recognition/trained.py pins. The digest pinned there was built with
# Tesseract 5.3.4, and another release of the tools may compile the same dictionary into other bytes.
#
# To move the pin, attach the file to a new release models-orusd-<n> together with NOTICE and the licences of orus, rus
# and ru_petr1708, then set PRE_REFORM_RELEASE and the digest in trained.py.
#
#     bash tools/build-orusd.sh [directory]
set -euo pipefail

readonly ORUS_URL='https://raw.githubusercontent.com/AButon-8/iskra_ocr/02f34dc42af9f78d022848e83e103b182c9af134/orus.traineddata'
readonly ORUS_DIGEST='cac59e7e4b8e29de87a1ab8c831c8abff5bfc4492f137adc3bd31ec9e8bf2a13'
readonly RUS_URL='https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/e12c65a915945e4c28e237a9b52bc4a8f39a0cec/rus.traineddata'
readonly RUS_DIGEST='b617eb6830ffabaaa795dd87ea7fd251adfe9cf0efe05eb9a2e8128b7728d6b6'
readonly WORDS_URL='https://raw.githubusercontent.com/slavenica/ru-petr1708-hunspell/d4bfc7f4934ff4594b2cf592e4c5a8946afd17fd/ru_petr1708/ru_petr1708.dic'
readonly WORDS_DIGEST='74091b88b18f3e9738caa06595578b8aedf3a223992a439905ff00df79669128'
# A word of one letter would make every speck and broken letter of a scan a word of the dictionary
readonly SHORTEST_WORD=2

target=$(realpath "${1:-.}")
work=$(mktemp -d)
trap 'rm -rf "${work}"' EXIT

fetch() {
	local url=$1 digest=$2 file=$3
	curl --fail --silent --show-error --location --output "${file}" "${url}"
	echo "${digest}  ${file}" | sha256sum --check --quiet
}

fetch "${ORUS_URL}" "${ORUS_DIGEST}" "${work}/orus.traineddata"
fetch "${RUS_URL}" "${RUS_DIGEST}" "${work}/rus.traineddata"
fetch "${WORDS_URL}" "${WORDS_DIGEST}" "${work}/ru_petr1708.dic"

combine_tessdata -u "${work}/orus.traineddata" "${work}/orusd." >/dev/null
combine_tessdata -u "${work}/rus.traineddata" "${work}/rus." >/dev/null
dawg2wordlist "${work}/rus.lstm-unicharset" "${work}/rus.lstm-punc-dawg" "${work}/punc.txt" >/dev/null
dawg2wordlist "${work}/rus.lstm-unicharset" "${work}/rus.lstm-number-dawg" "${work}/number.txt" >/dev/null

# The first line of the dictionary counts its forms. A form is kept once, and only when orus has every letter of it.
python3 - "${work}/orusd.lstm-unicharset" "${work}/ru_petr1708.dic" "${work}/words.txt" "${SHORTEST_WORD}" <<'PYTHON'
import sys

charset, dictionary, words, shortest = sys.argv[1:]
with open(charset, encoding='utf-8') as lines:
    letters = {line.split(' ')[0] for line in list(lines)[1:]}
with open(dictionary, encoding='utf-8') as lines:
    forms = [line.strip() for line in list(lines)[1:]]
kept = dict.fromkeys(form for form in forms if len(form) >= int(shortest) and set(form) <= letters)
with open(words, 'w', encoding='utf-8') as output:
    output.writelines(f'{form}\n' for form in kept)
PYTHON
echo "forms kept: $(wc -l <"${work}/words.txt")"

wordlist2dawg "${work}/words.txt" "${work}/orusd.lstm-word-dawg" "${work}/orusd.lstm-unicharset" >/dev/null
wordlist2dawg "${work}/punc.txt" "${work}/orusd.lstm-punc-dawg" "${work}/orusd.lstm-unicharset" >/dev/null
wordlist2dawg "${work}/number.txt" "${work}/orusd.lstm-number-dawg" "${work}/orusd.lstm-unicharset" >/dev/null
combine_tessdata "${work}/orusd." >/dev/null
tesseract --version 2>&1 | sed -n 1p
cp "${work}/orusd.traineddata" "${target}/orusd.traineddata"
sha256sum "${target}/orusd.traineddata"
