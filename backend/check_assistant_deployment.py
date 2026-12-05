"""Check guest access rejection, or signed-in chatbot behaviour with ASSISTANT_TEST_TOKEN.

Usage: python backend/check_assistant_deployment.py https://payvolution.onrender.com
"""
import json
import os
import sys
import urllib.request
import urllib.error


def main():
    base = sys.argv[1].rstrip('/') if len(sys.argv) == 2 else 'http://127.0.0.1:8000'
    checks = [
        ('Can I speak to admin?', lambda r: r.get('confirm_support_required') is True),
        ('Can you help me order food?', lambda r: 'cart' in r.get('reply', '').lower()
         and not r.get('confirm_support_required')),
    ]
    failed = False
    token = os.environ.get('ASSISTANT_TEST_TOKEN')
    for question, accepts in checks:
        try:
            request = urllib.request.Request(
                base + '/assistant/ask',
                data=json.dumps({'message': question, 'confirm_support': False}).encode(),
                headers={'Content-Type': 'application/json', **({'Authorization': f'Bearer {token}'} if token else {})}, method='POST')
            with urllib.request.urlopen(request, timeout=30) as response:
                passed = bool(token) and accepts(json.load(response))
            print(f'{"PASS" if passed else "FAIL"}: {question}')
            failed |= not passed
        except urllib.error.HTTPError as error:
            passed = not token and error.code in (401, 403)
            print(f'{"PASS" if passed else "FAIL"}: authentication check ({error.code})')
            failed |= not passed
        except Exception as error:
            print(f'FAIL: {question}: {type(error).__name__}')
            failed = True
    if failed:
        print('The endpoint is unavailable or does not have the expected chatbot behaviour.')
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
