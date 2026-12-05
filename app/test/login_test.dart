import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:meditrust_app/api.dart';
import 'package:meditrust_app/main.dart';
import 'package:meditrust_app/screens/auth.dart';
import 'package:meditrust_app/state.dart';

http.Response json(Object body, [int status = 200]) =>
    http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json'});

void main() {
  late MemoryTokenStore store;

  setUp(() {
    store = MemoryTokenStore();
    appState
      ..store = store
      ..user = null
      ..loading = false;
    api.token = null;
  });

  Future<void> logIn(WidgetTester tester, String password) async {
    await tester.pumpWidget(const MeditrustApp());
    await tester.enterText(find.byType(TextField).at(0), 'patient@example.com');
    await tester.enterText(find.byType(TextField).at(1), password);
    await tester.tap(find.widgetWithText(FilledButton, 'Log in'));
    await tester.pumpAndSettle();
  }

  testWidgets('wrong password shows the server message and stays on the login screen', (tester) async {
    api.client = MockClient((_) async => json({'detail': 'Wrong email or password'}, 401));
    await logIn(tester, 'nope');
    expect(find.text('Wrong email or password'), findsOneWidget);
    expect(find.byType(LoginScreen), findsOneWidget);
    expect(store.token, isNull);
  });

  testWidgets('successful login stores the token and opens the next step', (tester) async {
    api.client = MockClient((req) async {
      if (req.url.path == '/auth/login') {
        return json({
          'token': 'tok-1',
          'user': {'id': 1, 'role': 'patient', 'status': 'pending_contact', 'full_name': 'Test Patient'},
        });
      }
      return json({'detail': 'not stubbed'}, 404);
    });
    await logIn(tester, 'Passw0rd!');
    expect(store.token, 'tok-1');
    expect(find.byType(VerifyCodeScreen), findsOneWidget);
  });
}
