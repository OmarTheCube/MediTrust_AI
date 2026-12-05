import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:meditrust_app/api.dart';
import 'package:meditrust_app/main.dart';
import 'package:meditrust_app/screens/auth.dart';
import 'package:meditrust_app/screens/family.dart';
import 'package:meditrust_app/screens/messages.dart';
import 'package:meditrust_app/screens/patient.dart' show AccountCard, patientPages;
import 'package:meditrust_app/state.dart';
import 'package:meditrust_app/widgets.dart' show InfoBanner;

http.Response json(Object body, [int status = 200]) =>
    http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json'});

const guardian = {
  'id': 1,
  'role': 'patient',
  'status': 'active',
  'full_name': 'Laila',
  'account_type': 'adult',
  'dependents': 2,
};
const child = {
  'id': 7,
  'role': 'patient',
  'status': 'active',
  'full_name': 'Youssef',
  'account_type': 'child',
  'guardian_email': 'laila@example.com',
};

void main() {
  late MemoryTokenStore store;

  setUp(() async {
    store = MemoryTokenStore();
    appState
      ..store = store
      ..loading = false;
    if (appState.acting) await appState.stopActing();
    appState.user = Map<String, dynamic>.from(guardian);
    api.token = 'guardian-token';
    await store.write('guardian-token');
  });

  testWidgets('the guardian acts for a dependent and comes back', (tester) async {
    final calls = <String>[];
    api.client = MockClient((req) async {
      calls.add('${req.method} ${req.url.path} ${req.headers['Authorization']}');
      if (req.url.path == '/guardian/dependents') {
        return json([
          {
            'id': 7,
            'full_name': 'Youssef',
            'email': 'y@example.com',
            'account_type': 'child',
            'status': 'active',
            'birth_date': '2015-03-14',
            'needs_national_id': false,
          },
          {
            'id': 8,
            'full_name': 'Grandpa',
            'email': 'g@example.com',
            'account_type': 'elder',
            'status': 'pending_contact',
            'needs_national_id': false,
          },
        ]);
      }
      if (req.url.path == '/guardian/dependents/7/session') {
        return json({
          'token': 'child-token',
          'user': {
            ...child,
            'acting_guardian': {'id': 1, 'full_name': 'Laila'},
          },
        });
      }
      return json({'ok': true});
    });
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: FamilyTab())));
    await tester.pumpAndSettle();
    expect(find.text('Youssef · Child'), findsOneWidget);
    expect(find.textContaining('Waiting for the activation code'), findsOneWidget); // the elder
    expect(find.text('Act for'), findsOneWidget);

    await tester.tap(find.text('Act for'));
    await tester.pumpAndSettle();
    expect(appState.acting, isTrue);
    expect(api.token, 'child-token');
    expect(appState.name, 'Youssef');
    expect(appState.canAct, isTrue); // a child's account can act while the guardian is in it
    expect(store.token, 'guardian-token'); // the delegated session is never stored

    await appState.stopActing();
    expect(calls.last, 'POST /auth/logout Bearer child-token'); // ends the session on the child's account
    expect(appState.acting, isFalse);
    expect(api.token, 'guardian-token');
    expect(appState.name, 'Laila');
  });

  testWidgets('in the whole app, "Act for" switches the screen to the dependent (regression)', (tester) async {
    // The home used to be a const widget, so it was not rebuilt: the guardian's Family tab stayed on screen
    // with the child's session behind it, and "Act for" on the next person was refused by the server.
    final calls = <String>[];
    api.client = MockClient((req) async {
      calls.add('${req.method} ${req.url.path} ${req.headers['Authorization']}');
      if (req.url.path == '/guardian/dependents') {
        return json([
          {
            'id': 7,
            'full_name': 'Youssef',
            'email': 'y@example.com',
            'account_type': 'child',
            'status': 'active',
            'needs_national_id': false,
          },
        ]);
      }
      if (req.url.path == '/guardian/dependents/7/session') {
        return json({
          'token': 'child-token',
          'user': {
            ...child,
            'acting_guardian': {'id': 1, 'full_name': 'Laila'},
          },
        });
      }
      return json([]);
    });
    await tester.pumpWidget(const MeditrustApp(checkWarningsEvery: null));
    await tester.pumpAndSettle();
    expect(find.byType(FamilyTab), findsOneWidget);

    await tester.tap(find.text('Act for'));
    await tester.pumpAndSettle();
    expect(find.byType(FamilyTab), findsNothing);
    expect(find.textContaining('You are acting for Youssef'), findsOneWidget);
    expect(find.text('Back to my account'), findsOneWidget);

    await tester.tap(find.text('Back to my account'));
    await tester.pumpAndSettle();
    expect(find.byType(FamilyTab), findsOneWidget);
    expect(
      calls.where((c) => c.startsWith('GET /guardian/dependents')).every((c) => c.endsWith('guardian-token')),
      isTrue,
    ); // never asked with the child's session
  });

  testWidgets("a child's own account has a Family tab showing the guardian, and cannot edit details", (tester) async {
    appState.user = Map<String, dynamic>.from(child);
    api.client = MockClient((req) async {
      if (req.url.path == '/guardian/mine') {
        return json({
          'account_type': 'child',
          'guardian_email': 'laila@example.com',
          'guardian_name': 'Laila',
          'linked': true,
          'can_change': false,
        });
      }
      return json([]);
    });
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: MyGuardianTab())));
    await tester.pumpAndSettle();
    expect(find.text('Laila'), findsOneWidget);
    expect(find.text('Change caregiver'), findsNothing);
    expect(patientPages(child).first.label, 'Family');
    expect(patientPages(child, acting: true).map((p) => p.label), isNot(contains('Family')));

    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: AccountCard())));
    expect(find.text('Edit'), findsNothing);
    expect(find.byIcon(Icons.lock_outline), findsOneWidget);
  });

  testWidgets('an elder without a caregiver adds one with the code emailed to them', (tester) async {
    const elder = {
      'id': 8,
      'role': 'patient',
      'status': 'active',
      'full_name': 'Mahmoud',
      'account_type': 'elder',
      'email': 'm@example.com',
      'guardian_email': null,
    };
    appState.user = Map<String, dynamic>.from(elder);
    String? guardian;
    final posted = <String, Object?>{};
    api.client = MockClient((req) async {
      if (req.method == 'GET' && req.url.path == '/guardian/mine') {
        return json({
          'account_type': 'elder',
          'guardian_email': guardian,
          'guardian_name': null,
          'linked': false,
          'can_change': true,
        });
      }
      if (req.url.path == '/guardian/mine') {
        posted['request'] = jsonDecode(req.body);
        return json({
          'guardian_email': 'son@example.com',
          'message': 'We sent a code to son@example.com.',
          'dev_code': '654321',
        });
      }
      if (req.url.path == '/guardian/mine/confirm') {
        posted['confirm'] = jsonDecode(req.body);
        guardian = 'son@example.com';
        return json({
          'guardian': {},
          'user': {...elder, 'guardian_email': guardian},
        });
      }
      return json([]);
    });
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: MyGuardianTab())));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Add a caregiver'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'son@example.com');
    await tester.tap(find.text('Send code'));
    await tester.pumpAndSettle();
    expect(find.text('Development code: 654321'), findsOneWidget);
    await tester.enterText(find.byKey(const Key('code')), '654321');
    await tester.tap(find.text('Confirm'));
    await tester.pumpAndSettle();
    expect(posted, {
      'request': {'email': 'son@example.com'},
      'confirm': {'code': '654321'},
    });
    expect(appState.user!['guardian_email'], 'son@example.com');
    expect(find.text('Change caregiver'), findsOneWidget);
  });

  test('a child alone cannot act and sees the guardian banner; adults see none', () {
    appState.user = Map<String, dynamic>.from(child);
    expect(appState.canAct, isFalse);
    expect(patientBanner(), isA<InfoBanner>());
    appState.user = Map<String, dynamic>.from(guardian);
    expect(appState.canAct, isTrue);
    expect(patientBanner(), isNull);
  });

  test('the Family tab is there only for guardians', () {
    expect(patientPages(guardian, guardian: true).first.label, 'Family');
    expect(patientPages(guardian).map((p) => p.label), isNot(contains('Family')));
  });

  testWidgets('a child alone sees why they cannot write to a physician', (tester) async {
    appState.user = Map<String, dynamic>.from(child);
    api.client = MockClient(
      (_) async => json({
        'conversation': {
          'id': 3,
          'patient': {'id': 7, 'full_name': 'Youssef'},
          'physician': {'id': 2, 'full_name': 'Dr. Sara', 'specialty': 'Pediatrics'},
          'can_send': false,
          'can_attach': false,
        },
        'messages': [
          {'id': 1, 'mine': true, 'text': 'For my son', 'by_guardian': true, 'created_at': '2026-12-04T10:00:00'},
        ],
      }),
    );
    await tester.pumpWidget(const MaterialApp(home: ThreadScreen(conversationId: 3, title: 'Dr. Sara')));
    await tester.pumpAndSettle();
    expect(find.byType(TextField), findsNothing);
    expect(find.byType(GuardianOnlyNote), findsOneWidget);
    expect(find.textContaining('Written by the guardian'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets("the child's national ID is sent and opens the account", (tester) async {
    appState.user = {...child, 'status': 'pending_id'};
    String? sent;
    api.client = MockClient((req) async {
      sent = req.body;
      return json({'user': child});
    });
    await tester.pumpWidget(const MaterialApp(home: ChildIdScreen()));
    await tester.enterText(find.byType(TextField), '31503140101235');
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(jsonDecode(sent!), {'national_id': '31503140101235'});
    expect(appState.status, 'active');
  });
}
