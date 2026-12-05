import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:meditrust_app/api.dart';
import 'package:meditrust_app/screens/chatbot.dart';

http.Response json(Object body, [int status = 200]) =>
    http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json'});

Widget host(ChatSession session) => MaterialApp(
  home: Scaffold(body: ChatbotTab(session: session)),
);

void main() {
  setUp(() => api.token = 'tok');

  testWidgets('a suggestion is sent and the reply shows with a physician chip', (tester) async {
    Map<dynamic, dynamic>? sent;
    api.client = MockClient((req) async {
      sent = jsonDecode(req.body) as Map;
      return json({
        'reply': 'Dr. Sara Nabil sees heart-related concerns in Alexandria.',
        'physicians': [
          {
            'id': 7,
            'full_name': 'Dr. Sara Nabil',
            'specialty': 'Cardiology',
            'rating': {'average': 4.5, 'count': 2},
          },
        ],
        'physicians_basis': 'mentioned',
        'emergency': false,
      });
    });
    await tester.pumpWidget(host(ChatSession()));
    await tester.tap(find.text('Find a cardiologist in Cairo'));
    await tester.pumpAndSettle();

    expect(sent!['message'], 'Find a cardiologist in Cairo');
    expect(sent!['conversation_id'], matches(RegExp(r'^[0-9a-f]{32}$')));
    expect(find.text('Dr. Sara Nabil sees heart-related concerns in Alexandria.'), findsOneWidget);
    expect(find.text('Physicians mentioned'), findsOneWidget);
    expect(find.textContaining('Dr. Sara Nabil · Cardiology'), findsOneWidget);
  });

  testWidgets('an emergency reply is marked', (tester) async {
    api.client = MockClient(
      (_) async => json({'reply': 'If this is an emergency, call 123 now.', 'physicians': [], 'emergency': true}),
    );
    await tester.pumpWidget(host(ChatSession()));
    await tester.enterText(find.byType(TextField), 'I have chest pain');
    await tester.tap(find.byTooltip('Send'));
    await tester.pumpAndSettle();
    expect(find.text('Emergency? Call 123'), findsOneWidget);
  });

  testWidgets('an error offers a retry in the same conversation', (tester) async {
    var calls = 0;
    final sent = <Map<dynamic, dynamic>>[];
    api.client = MockClient((req) async {
      calls++;
      sent.add(jsonDecode(req.body) as Map);
      if (calls == 1) return json({'detail': 'The chatbot could not answer right now.'}, 502);
      return json({'reply': 'Open Documents and press Upload.', 'physicians': [], 'emergency': false});
    });
    final session = ChatSession();
    await tester.pumpWidget(host(session));
    await tester.enterText(find.byType(TextField), 'How do I upload?');
    await tester.tap(find.byTooltip('Send'));
    await tester.pumpAndSettle();
    expect(find.text('The chatbot could not answer right now.'), findsOneWidget);

    await tester.tap(find.text('Try again'));
    await tester.pumpAndSettle();
    expect(find.text('Open Documents and press Upload.'), findsOneWidget);
    expect(sent.map((b) => b['message']), ['How do I upload?', 'How do I upload?']);
    expect(sent[1]['conversation_id'], sent[0]['conversation_id']); // the retry continues the same chat
    expect(session.lines.where((l) => l.role == 'error'), isEmpty);
  });
}
