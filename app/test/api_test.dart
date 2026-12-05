import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:meditrust_app/api.dart';

http.Response json(Object body, int status) =>
    http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json'});

void main() {
  test('server error detail becomes the exception message', () async {
    final api = ApiClient(client: MockClient((_) async => json({'detail': 'Wrong email or password'}, 401)));
    expect(
      () => api.post('/auth/login', {}),
      throwsA(
        isA<ApiException>()
            .having((e) => e.status, 'status', 401)
            .having((e) => e.message, 'message', 'Wrong email or password'),
      ),
    );
  });

  test('validation errors list the field and the reason', () async {
    final api = ApiClient(
      client: MockClient(
        (_) async => json({
          'detail': [
            {
              'loc': ['body', 'email'],
              'msg': 'value is not a valid email address',
            },
          ],
        }, 422),
      ),
    );
    await expectLater(
      api.post('/auth/register', {}),
      throwsA(isA<ApiException>().having((e) => e.message, 'message', 'email: value is not a valid email address')),
    );
  });

  test('401 with a token signs the user out', () async {
    var signedOut = false;
    final api = ApiClient(client: MockClient((_) async => json({'detail': 'Session ended'}, 401)))
      ..token = 'old'
      ..onUnauthorized = () => signedOut = true;
    await expectLater(api.get('/auth/me'), throwsA(isA<ApiException>()));
    expect(signedOut, isTrue);
  });

  test('an unreachable server gives a readable error', () async {
    final api = ApiClient(client: MockClient((_) async => throw http.ClientException('refused')));
    await expectLater(
      api.get('/health'),
      throwsA(
        isA<ApiException>()
            .having((e) => e.status, 'status', 0)
            .having((e) => e.message, 'message', contains('Cannot reach the server')),
      ),
    );
  });

  test('the bearer token is sent', () async {
    String? auth;
    final api = ApiClient(
      client: MockClient((req) async {
        auth = req.headers['Authorization'];
        return json({'ok': true}, 200);
      }),
    )..token = 'abc';
    await api.get('/auth/me');
    expect(auth, 'Bearer abc');
  });
}
