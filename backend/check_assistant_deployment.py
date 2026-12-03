"""Check public chatbot behaviour without logging in or creating support tickets.

Usage: python backend/check_assistant_deployment.py https://payvolution.onrender.com
"""
import json
import sys
import urllib.request


def main():
    base = sys.argv[1].rstrip('/') if len(sys.argv) == 2 else 'http://127.0.0.1:8000'
    checks = [
        ('Can I speak to admin?', lambda r: r.get('confirm_support_required') is True),
        ('Can you help me order food?', lambda r: 'cart' in r.get('reply', '').lower()
         and not r.get('confirm_support_required')),
    ]
    failed = False
    for question, accepts in checks:
        try:
            request = urllib.request.Request(
                base + '/assistant/ask',
                data=json.dumps({'message': question, 'confirm_support': False}).encode(),
                headers={'Content-Type': 'application/json'}, method='POST')
            with urllib.request.urlopen(request, timeout=30) as response:
                passed = accepts(json.load(response))
            print(f'{"PASS" if passed else "FAIL"}: {question}')
            failed |= not passed
        except Exception as error:
            print(f'FAIL: {question}: {type(error).__name__}')
            failed = True
    if failed:
        print('The endpoint is unavailable or does not have the expected chatbot behaviour.')
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
