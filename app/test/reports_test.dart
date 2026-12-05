import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:meditrust_app/api.dart';
import 'package:meditrust_app/main.dart';
import 'package:meditrust_app/screens/admin.dart';
import 'package:meditrust_app/screens/reports.dart';
import 'package:meditrust_app/state.dart';
import 'package:meditrust_app/warnings.dart';

http.Response json(Object body, [int status = 200]) =>
    http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json'});

const physician = {'id': 2, 'role': 'physician', 'status': 'active', 'full_name': 'Dr. Sara', 'account_type': 'adult'};

Map<String, dynamic> person(int id, String name, String role, {String status = 'active'}) => {
  'id': id,
  'full_name': name,
  'email': '${name.toLowerCase().replaceAll(' ', '.')}@example.com',
  'role': role,
  'account_type': 'adult',
  'status': status,
  'warnings': 0,
  'reports_against': 1,
};

void main() {
  setUp(() {
    appState
      ..store = MemoryTokenStore()
      ..loading = false;
    api.token = 'tok';
    warningCenter.update(const []);
  });

  testWidgets('the report dialog needs a category and a description, then sends them', (tester) async {
    Map<String, dynamic>? sent;
    api.client = MockClient((req) async {
      sent = jsonDecode(req.body) as Map<String, dynamic>;
      return json({'id': 1, 'status': 'open'});
    });
    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(body: ReportButton(personId: 2, name: 'Dr. Sara', conversationId: 9)),
      ),
    );
    await tester.tap(find.text('Report'));
    await tester.pumpAndSettle();

    await tester.tap(find.text('Send report'));
    await tester.pump();
    expect(find.text('Choose what happened'), findsOneWidget);
    await tester.tap(find.text('Harassment or threats'));
    await tester.enterText(find.byType(TextField), 'too short');
    await tester.tap(find.text('Send report'));
    await tester.pump();
    expect(find.text('Describe what happened in at least 10 characters'), findsOneWidget);
    expect(sent, isNull);

    await tester.enterText(find.byType(TextField), '  She insulted me in our messages.  ');
    await tester.tap(find.text('Send report'));
    await tester.pumpAndSettle();
    expect(sent, {
      'reported_id': 2,
      'category': 'harassment',
      'description': 'She insulted me in our messages.',
      'conversation_id': 9,
    });
    expect(find.textContaining('Report sent'), findsOneWidget);
  });

  testWidgets('warnings from sign-in pop up as a toast over the app until acknowledged', (tester) async {
    final calls = <String>[];
    api.client = MockClient((req) async {
      calls.add('${req.method} ${req.url.path}');
      return json(req.url.path.startsWith('/warnings/') ? {'id': 5} : []);
    });
    appState.user = {
      ...physician,
      'warnings': [
        {'id': 5, 'message': 'Please keep your messages respectful.', 'created_at': '2026-12-04T10:00:00'},
        {'id': 6, 'message': 'Answer patients politely.', 'created_at': '2026-12-04T11:00:00'},
      ],
    };
    await tester.pumpWidget(const MeditrustApp(checkWarningsEvery: null));
    await tester.pumpAndSettle();
    expect(find.text('Warning from MediTrust'), findsOneWidget);
    expect(find.text('Please keep your messages respectful.'), findsOneWidget);
    expect(find.text('1 of 2'), findsOneWidget);
    expect(find.text('Messages'), findsWidgets); // the app is still there behind the toast

    await tester.tap(find.text('I understand'));
    await tester.pumpAndSettle();
    expect(calls, contains('POST /warnings/5/acknowledge'));
    expect(find.text('Answer patients politely.'), findsOneWidget); // the next one slides in
    await tester.tap(find.text('I understand'));
    await tester.pumpAndSettle();
    expect(calls, contains('POST /warnings/6/acknowledge'));
    expect(find.text('Warning from MediTrust'), findsNothing);
    appState.user = null;
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a warning given while the user is in the app reaches them at the next check', (tester) async {
    var given = false;
    api.client = MockClient((req) async {
      if (req.url.path == '/warnings') {
        return json(
          given
              ? [
                  {
                    'id': 9,
                    'message': 'Do not share other patients\' data.',
                    'created_at': '2026-12-04T12:00:00',
                    'acknowledged_at': null,
                  },
                ]
              : [],
        );
      }
      return json([]);
    });
    var notified = 0;
    void observer() => notified++;
    warningCenter.addListener(observer);
    appState.user = Map<String, dynamic>.from(physician);
    await tester.pumpWidget(const MeditrustApp(checkWarningsEvery: Duration(seconds: 30)));
    await tester.pumpAndSettle();
    expect(find.text('Warning from MediTrust'), findsNothing);

    given = true; // an administrator validates a report now
    await tester.pump(const Duration(seconds: 31));
    await tester.pumpAndSettle();
    expect(find.text("Do not share other patients' data."), findsOneWidget);
    expect(notified, 1); // observers are told once, not at every check
    await tester.pump(const Duration(seconds: 31));
    expect(notified, 1);

    warningCenter.removeListener(observer);
    appState.user = null;
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets("a child's account alone has no Report button; the guardian's session has one", (tester) async {
    appState.user = {'id': 7, 'role': 'patient', 'status': 'active', 'full_name': 'Youssef', 'account_type': 'child'};
    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(body: ReportButton(personId: 2, name: 'Dr. Sara')),
      ),
    );
    expect(find.text('Report'), findsNothing);
    appState.user = Map<String, dynamic>.from(physician);
    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(body: ReportButton(personId: 3, name: 'Youssef')),
      ),
    );
    expect(find.text('Report'), findsOneWidget);
  });

  testWidgets('the admin reads the whole conversation behind a report', (tester) async {
    final paths = <String>[];
    api.client = MockClient((req) async {
      paths.add(req.url.path);
      if (req.url.path.contains('/files/')) return http.Response('not an image', 404);
      return json({
        'conversation': {
          'id': 4,
          'patient': {'id': 7, 'full_name': 'Youssef', 'account_type': 'child'},
          'physician': {'id': 2, 'full_name': 'Dr. Sara', 'specialty': 'Pediatrics'},
        },
        'messages': [
          {
            'id': 1,
            'sender': 'patient',
            'text': 'His fever is back',
            'by_guardian': 'Laila',
            'file': null,
            'created_at': '2026-12-04T09:00:00',
          },
          {
            'id': 2,
            'sender': 'patient',
            'text': '',
            'by_guardian': 'Laila',
            'file': {'name': 'cbc.png', 'mime': 'image/png', 'size': 10},
            'created_at': '2026-12-04T09:01:00',
          },
          {
            'id': 3,
            'sender': 'physician',
            'text': 'Stop bothering me',
            'by_guardian': null,
            'file': null,
            'created_at': '2026-12-04T09:05:00',
          },
        ],
      });
    });
    await tester.pumpWidget(const MaterialApp(home: ReportConversationScreen(reportId: 3)));
    await tester.pumpAndSettle();
    expect(paths.first, '/admin/reports/3/conversation');
    expect(find.textContaining('Youssef · Child (patient) and Dr. Sara, Pediatrics'), findsOneWidget);
    expect(find.text('His fever is back'), findsOneWidget);
    expect(find.text('Stop bothering me'), findsOneWidget);
    expect(find.textContaining('written by the guardian Laila'), findsNWidgets(2));
    expect(find.text('Document: cbc.png'), findsOneWidget);
    expect(paths, contains('/admin/reports/3/files/2'));
  });

  testWidgets('the admin sees who reported whom and why, and validates with a warning', (tester) async {
    Map<String, dynamic>? validated;
    var reloaded = 0;
    api.client = MockClient((req) async {
      validated = jsonDecode(req.body) as Map<String, dynamic>;
      return json({'id': 3});
    });
    final report = {
      'id': 3,
      'category': 'unprofessional',
      'description': 'The doctor shouted at my son.',
      'status': 'open',
      'created_at': '2026-12-04T09:00:00',
      'conversation_id': 4,
      'filed_from_conversation': true,
      'reporter': {...person(7, 'Youssef', 'patient'), 'account_type': 'child'},
      'reported': person(2, 'Dr Sara', 'physician'),
      'filed_by_guardian': {'id': 1, 'full_name': 'Laila', 'email': 'laila@example.com'},
    };
    await tester.binding.setSurfaceSize(const Size(1000, 900));
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(body: SingleChildScrollView(child: ReportCard(report, () => reloaded++))),
      ),
    );
    expect(find.text('Youssef · Patient · Child'), findsOneWidget);
    expect(find.text('Dr Sara · Physician'), findsOneWidget);
    expect(find.text('The doctor shouted at my son.'), findsOneWidget);
    expect(find.textContaining('Filed by their guardian Laila'), findsOneWidget);
    expect(find.text('Sent from their conversation.'), findsOneWidget);
    expect(find.text('Read conversation'), findsOneWidget);
    expect(find.text('Under review'), findsOneWidget);
    expect(find.text('Block Dr Sara'), findsOneWidget);

    await tester.tap(find.text('Validate and warn'));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'Warning shown to the user'), 'Speak calmly to patients.');
    await tester.tap(find.widgetWithText(FilledButton, 'Validate and warn').last);
    await tester.pumpAndSettle();
    expect(validated, {'warning': 'Speak calmly to patients.'});
    expect(reloaded, 1);
    await tester.binding.setSurfaceSize(null);
  });

  testWidgets('my reports show what became of them', (tester) async {
    api.client = MockClient(
      (_) async => json([
        {
          'id': 1,
          'category': 'spam',
          'description': 'Kept sending ads',
          'status': 'validated',
          'created_at': '2026-12-01T09:00:00',
          'by_guardian': false,
          'reported': {'id': 2, 'full_name': 'Dr. Sara'},
        },
        {
          'id': 2,
          'category': 'other',
          'description': 'Something odd',
          'status': 'dismissed',
          'created_at': '2026-12-02T09:00:00',
          'by_guardian': true,
          'reported': {'id': 3, 'full_name': 'Dr. Omar'},
        },
      ]),
    );
    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(body: SingleChildScrollView(child: MyReportsCard())),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Dr. Sara · Spam'), findsOneWidget);
    expect(find.text('Action taken'), findsOneWidget);
    expect(find.text('No action'), findsOneWidget);
    expect(find.textContaining('by your guardian'), findsOneWidget);
  });
}
