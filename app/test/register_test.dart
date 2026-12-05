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
  Map<String, dynamic>? sent;

  setUp(() {
    appState
      ..store = MemoryTokenStore()
      ..user = null
      ..devCode = null
      ..loading = false;
    api.token = null;
    sent = null;
    api.client = MockClient((req) async {
      if (req.url.path == '/meta') {
        return json({
          'specialties': ['Cardiology'],
        });
      }
      if (req.url.path == '/auth/register') {
        sent = Map<String, dynamic>.from(jsonDecode(req.body) as Map);
        final guardian = sent!['guardian_email'];
        return json({
          'token': 'tok',
          'dev_code': '123456',
          'user': {
            'id': 9,
            'role': 'patient',
            'status': 'pending_contact',
            'full_name': sent!['full_name'],
            'email': sent!['email'],
            'phone': sent!['phone'],
            'account_type': sent!['account_type'],
            'guardian_email': guardian,
          },
        });
      }
      return json({'detail': 'not stubbed'}, 404);
    });
  });

  Future<void> openRegister(WidgetTester tester) async {
    await tester.pumpWidget(const MaterialApp(home: RegisterScreen()));
    await tester.pumpAndSettle();
  }

  Future<void> fill(WidgetTester tester, String label, String text) =>
      tester.enterText(find.widgetWithText(TextFormField, label), text);

  testWidgets('the first step offers adult, child and elder', (tester) async {
    await openRegister(tester);
    expect(find.text('I am an adult (18+)'), findsOneWidget);
    expect(find.text('I am a child'), findsOneWidget);
    expect(find.text('I am an elder'), findsOneWidget);
    expect(find.byType(TextFormField), findsNothing);
  });

  testWidgets('a child gives a guardian email instead of a phone', (tester) async {
    await openRegister(tester);
    await tester.tap(find.text('I am a child'));
    await tester.pumpAndSettle();
    expect(find.widgetWithText(TextFormField, 'Phone'), findsNothing);
    expect(find.text('Patient'), findsNothing); // no physician option
    await fill(tester, 'Full name', 'Young Patient');
    await fill(tester, 'Email', 'kid@example.com');
    await fill(tester, "Parent's or guardian's email", 'parent@example.com');
    await fill(tester, 'Password', 'Passw0rd!');
    await fill(tester, 'Confirm password', 'Passw0rd!');
    await tester.ensureVisible(find.text('Create account'));
    await tester.tap(find.text('Create account'));
    await tester.pumpAndSettle();
    expect(sent, {
      'account_type': 'child',
      'full_name': 'Young Patient',
      'email': 'kid@example.com',
      'guardian_email': 'parent@example.com',
      'password': 'Passw0rd!',
      'role': 'patient',
    });
  });

  Future<void> chooseElder(WidgetTester tester, {String? caregiver}) async {
    await tester.ensureVisible(find.text('I am an elder'));
    await tester.tap(find.text('I am an elder'));
    await tester.pumpAndSettle();
    expect(find.text('Add a caregiver?'), findsOneWidget); // the pop-up
    if (caregiver == null) {
      await tester.tap(find.text('Skip'));
    } else {
      await tester.enterText(find.byKey(const Key('caregiver-email')), caregiver);
      await tester.tap(find.text('Add caregiver'));
    }
    await tester.pumpAndSettle();
  }

  testWidgets('an elder gives a caregiver email; the same email as theirs is refused', (tester) async {
    await openRegister(tester);
    await chooseElder(tester, caregiver: 'same@example.com');
    await fill(tester, 'Full name', 'Older Patient');
    await fill(tester, 'Email', 'same@example.com');
    await fill(tester, "Caregiver's or family member's email", 'same@example.com');
    await fill(tester, 'Password', 'Passw0rd!');
    await fill(tester, 'Confirm password', 'Passw0rd!');
    await tester.ensureVisible(find.text('Create account'));
    await tester.tap(find.text('Create account'));
    await tester.pumpAndSettle();
    expect(find.text('Use a different email from yours'), findsOneWidget);
    expect(sent, isNull);

    await fill(tester, "Caregiver's or family member's email", 'son@example.com');
    await tester.ensureVisible(find.text('Create account'));
    await tester.tap(find.text('Create account'));
    await tester.pumpAndSettle();
    expect(sent!['account_type'], 'elder');
    expect(sent!['guardian_email'], 'son@example.com');
  });

  testWidgets('an elder can skip the caregiver: the code then goes to their own email', (tester) async {
    await openRegister(tester);
    await chooseElder(tester);
    expect(find.widgetWithText(TextFormField, "Caregiver's or family member's email"), findsNothing);
    expect(find.text('Add a caregiver after all'), findsOneWidget);
    expect(find.textContaining('We will email a code to you'), findsOneWidget);
    await fill(tester, 'Full name', 'Older Patient');
    await fill(tester, 'Email', 'alone@example.com');
    await fill(tester, 'Password', 'Passw0rd!');
    await fill(tester, 'Confirm password', 'Passw0rd!');
    await tester.ensureVisible(find.text('Create account'));
    await tester.tap(find.text('Create account'));
    await tester.pumpAndSettle();
    expect(sent!['account_type'], 'elder');
    expect(sent!.containsKey('guardian_email'), isFalse);
  });

  testWidgets('the caregiver pop-up needs a valid email unless skipped', (tester) async {
    await openRegister(tester);
    await tester.ensureVisible(find.text('I am an elder'));
    await tester.tap(find.text('I am an elder'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Add caregiver'));
    await tester.pumpAndSettle();
    expect(find.text('Enter a valid email, or skip'), findsOneWidget);
    expect(find.text('Add a caregiver?'), findsOneWidget); // still open
  });

  testWidgets('adult registration still asks for a phone and offers physician', (tester) async {
    await openRegister(tester);
    await tester.ensureVisible(find.text('I am an adult (18+)'));
    await tester.tap(find.text('I am an adult (18+)'));
    await tester.pumpAndSettle();
    expect(find.widgetWithText(TextFormField, 'Phone'), findsOneWidget);
    expect(find.text('Physician'), findsOneWidget);
    await tester.ensureVisible(find.text('Back: choose another account type'));
    await tester.tap(find.text('Back: choose another account type'));
    await tester.pumpAndSettle();
    expect(find.text('I am a child'), findsOneWidget);
  });

  testWidgets('the code screen tells a child to ask their guardian', (tester) async {
    appState.user = {
      'id': 9,
      'role': 'patient',
      'status': 'pending_contact',
      'full_name': 'Young Patient',
      'email': 'kid@example.com',
      'phone': null,
      'account_type': 'child',
      'guardian_email': 'parent@example.com',
    };
    api.token = 'tok';
    await tester.pumpWidget(const MeditrustApp());
    await tester.pumpAndSettle();
    expect(find.byType(VerifyCodeScreen), findsOneWidget);
    expect(find.textContaining('parent or guardian at parent@example.com'), findsOneWidget);
  });
}
