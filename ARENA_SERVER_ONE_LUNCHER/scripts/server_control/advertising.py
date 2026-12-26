"""Read-only advertising availability for the desktop server operator."""
from __future__ import annotations

from urllib.parse import urlsplit


def admin_url(config):
    """Use the effective API address, never a remembered LAN/client profile."""
    base = str(config.get('base_url', '')).rstrip('/')
    parsed = urlsplit(base)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        return ''
    return base + '/sponsorship/admin'


def inspect(runtime):
    # The server bounds its codec probe at 5s and schema probe at 3s.
    result = runtime._request('/sponsorship/status', timeout=10)
    data = result.get('data')
    if result.get('ok') and isinstance(data, dict) and 'upload_available' in data:
        return dict(data, url=admin_url(runtime.config))
    status = result.get('status_code')
    message = ('На сервері немає підтримки рекламної консолі. Оновіть сервер із поточного пакета.'
               if status == 404 else 'Сервер не підтвердив доступність реклами.')
    if result.get('error'):
        message += '\nПричина з’єднання: ' + str(result['error'])
    return {'available': False, 'upload_available': False, 'url': admin_url(runtime.config),
            'causes': [{'code': 'api_unavailable', 'message': message,
                        'action': 'Запустіть сервер і перевірте його готовність у «Діагностика». Перевірте налаштовану адресу та порт.'}]}
