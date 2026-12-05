import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:meditrust_app/api.dart';
import 'package:meditrust_app/screens/messages.dart';
import 'package:meditrust_app/screens/patient.dart' show patientPages;
import 'package:meditrust_app/state.dart';

http.Response json(Object body, [int status = 200]) =>
    http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json'});

Map<String, dynamic> conv({bool canSend = true, bool canAttach = true}) => {
  'id': 3,
  'patient': {'id': 1, 'full_name': 'Patient One'},
  'physician': {'id': 2, 'full_name': 'Dr. Sara Nabil', 'specialty': 'Cardiology', 'available': true},
  'last_message': null,
  'last_message_at': null,
  'unread': 0,
  'can_send': canSend,
  'can_attach': canAttach,
};

Map<String, dynamic> msg(int id, String text, {bool mine = true, Map<String, dynamic>? file}) => {
  'id': id,
  'conversation_id': 3,
  'mine': mine,
  'sender': mine ? 'patient' : 'physician',
  'text': text,
  'file': file,
  'created_at': '2026-12-03T10:0$id:00',
};

Future<void> show(WidgetTester tester, Widget w) async {
  await tester.pumpWidget(MaterialApp(home: w));
  await tester.pumpAndSettle();
}

/// Removes the screen so its polling timer is cancelled before the test ends.
Future<void> close(WidgetTester tester) => tester.pumpWidget(const SizedBox());

void main() {
  setUp(() => api.token = 'tok');

  testWidgets('patient sees the thread, can attach, and a sent message appears', (tester) async {
    appState.setUser({'id': 1, 'role': 'patient', 'full_name': 'Patient One'});
    final posted = <String>[];
    api.client = MockClient((req) async {
      if (req.method == 'GET') {
        return json({
          'conversation': conv(),
          'messages': [msg(1, 'Hello doctor'), msg(2, 'Hello', mine: false)],
        });
      }
      posted.add('${req.url.path} ${req.body}');
      return json(msg(3, 'Is Monday possible?'));
    });
    await show(tester, const ThreadScreen(conversationId: 3, title: 'Dr. Sara Nabil'));
    expect(find.text('Hello doctor'), findsOneWidget);
    expect(find.byTooltip('Send a document'), findsOneWidget);

    await tester.enterText(find.byType(TextField), 'Is Monday possible?');
    await tester.tap(find.byTooltip('Send'));
    await tester.pumpAndSettle();
    expect(posted, ['/messages/conversations/3/messages {"text":"Is Monday possible?"}']);
    expect(find.text('Is Monday possible?'), findsOneWidget);
    await close(tester);
  });

  testWidgets('a physician has no attach button', (tester) async {
    appState.setUser({'id': 2, 'role': 'physician', 'full_name': 'Dr. Sara Nabil'});
    api.client = MockClient(
      (_) async => json({
        'conversation': conv(canAttach: false),
        'messages': [
          msg(1, 'My scan', mine: false, file: {'name': 'scan.pdf', 'mime': 'application/pdf', 'size': 1000}),
        ],
      }),
    );
    await show(tester, const ThreadScreen(conversationId: 3, title: 'Patient One'));
    expect(find.text('scan.pdf'), findsOneWidget);
    expect(find.byTooltip('Send a document'), findsNothing);
    expect(find.byType(TextField), findsOneWidget);
    await close(tester);
  });

  testWidgets('a physician cannot write before the patient has', (tester) async {
    appState.setUser({'id': 2, 'role': 'physician', 'full_name': 'Dr. Sara Nabil'});
    api.client = MockClient(
      (_) async => json({'conversation': conv(canSend: false, canAttach: false), 'messages': []}),
    );
    await show(tester, const ThreadScreen(conversationId: 3, title: 'Patient One'));
    expect(find.byType(TextField), findsNothing);
    expect(find.text('You can answer once the patient writes to you.'), findsOneWidget);
    await close(tester);
  });

  testWidgets('the list shows the other person, a preview and unread messages', (tester) async {
    appState.setUser({'id': 2, 'role': 'physician', 'full_name': 'Dr. Sara Nabil'});
    api.client = MockClient(
      (_) async => json([
        {
          ...conv(canAttach: false),
          'last_message': msg(4, 'Here are my results', mine: false),
          'last_message_at': '2026-12-03T10:04:00',
          'unread': 2,
        },
      ]),
    );
    await show(tester, const Scaffold(body: ConversationsTab()));
    expect(find.text('Patient One'), findsOneWidget);
    expect(find.text('Here are my results'), findsOneWidget);
    expect(find.text('2'), findsOneWidget);
    await close(tester);
  });

  testWidgets('neither side can delete a conversation', (tester) async {
    for (final user in [
      {'id': 1, 'role': 'patient', 'full_name': 'Patient One'},
      {'id': 2, 'role': 'physician', 'full_name': 'Dr. Sara Nabil'},
    ]) {
      appState.setUser(user);
      final methods = <String>{};
      api.client = MockClient((req) async {
        methods.add(req.method);
        return json({
          'conversation': conv(),
          'messages': [msg(1, 'Hello doctor')],
        });
      });
      await show(tester, const ThreadScreen(conversationId: 3, title: 'Someone'));
      expect(find.byIcon(Icons.delete_outline), findsNothing);
      expect(find.textContaining('Delete'), findsNothing);
      expect(methods, {'GET'});
      await close(tester);
    }
  });

  test('children and elders get no Chatbot tab', () {
    List<String> labels(Map<String, dynamic> u) => patientPages(u).map((p) => p.label).toList();
    expect(labels({'account_type': 'adult'}), contains('Chatbot'));
    expect(labels({'account_type': 'child', 'guardian_email': 'parent@example.com'}), isNot(contains('Chatbot')));
    expect(labels({'account_type': 'elder', 'guardian_email': 'son@example.com'}), isNot(contains('Chatbot')));
    expect(labels({'account_type': 'elder', 'guardian_email': 'son@example.com'}), contains('Messages'));
  });
}
