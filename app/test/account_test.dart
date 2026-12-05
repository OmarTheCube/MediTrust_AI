import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:meditrust_app/api.dart';
import 'package:meditrust_app/screens/patient.dart' show AccountCard;
import 'package:meditrust_app/state.dart';

http.Response json(Object body, [int status = 200]) =>
    http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json'});

const user = {
  'id': 1,
  'role': 'patient',
  'status': 'active',
  'full_name': 'Laila Mostafa',
  'account_type': 'adult',
  'email': 'old@example.com',
  'phone': '+201000000201',
  'email_verified': true,
};

void main() {
  setUp(() {
    appState
      ..store = MemoryTokenStore()
      ..loading = false
      ..user = Map<String, dynamic>.from(user);
    api.token = 'tok';
  });

  testWidgets('a new email is used only after the code sent to it is entered', (tester) async {
    final calls = <String>[];
    api.client = MockClient((req) async {
      calls.add('${req.method} ${req.url.path} ${req.body}');
      if (req.method == 'PATCH' && req.url.path == '/auth/me') {
        return json({
          ...user,
          'email_change': {
            'new_email': 'new@example.com',
            'dev_code': '123456',
            'message': 'We sent a code to new@example.com. Enter it to switch your account to this address.',
          },
        });
      }
      if (req.url.path == '/auth/me/email/confirm') {
        return json({...user, 'email': 'new@example.com'});
      }
      return json({'ok': true});
    });
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: AccountCard())));

    await tester.tap(find.text('Edit'));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'Email'), 'new@example.com');
    await tester.enterText(find.widgetWithText(TextField, 'Current password'), 'Passw0rd!');
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();

    // Saved, but the account keeps its old email until the code is confirmed.
    expect(appState.user!['email'], 'old@example.com');
    expect(find.text('Confirm your new email'), findsOneWidget);
    expect(find.textContaining('We sent a code to new@example.com'), findsOneWidget);
    expect(find.text('Development code: 123456'), findsOneWidget);

    await tester.enterText(find.byKey(const Key('code')), '123456');
    await tester.tap(find.text('Confirm'));
    await tester.pumpAndSettle();
    expect(calls.last, 'POST /auth/me/email/confirm {"code":"123456"}');
    expect(appState.user!['email'], 'new@example.com');
    expect(find.text('Email changed to new@example.com'), findsOneWidget);
  });

  testWidgets('saving without a new email asks for no code', (tester) async {
    api.client = MockClient((req) async => json(user));
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: AccountCard())));
    await tester.tap(find.text('Edit'));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'Current password'), 'Passw0rd!');
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(find.text('Confirm your new email'), findsNothing);
    expect(find.text('Account updated'), findsOneWidget);
  });
}
