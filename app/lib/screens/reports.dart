import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../state.dart';
import '../util.dart';
import '../widgets.dart';

const reportCategories = {
  'harassment': 'Harassment or threats',
  'inappropriate': 'Inappropriate messages or content',
  'unprofessional': 'Unprofessional behaviour',
  'fraud': 'Fraud or a false identity',
  'privacy': 'Sharing my information without permission',
  'spam': 'Spam',
  'other': 'Something else',
};

String reportCategoryLabel(dynamic c) => reportCategories['$c'] ?? humanize('$c');

/// The report's status in words, coloured like the app's other statuses.
Widget reportStatusChip(String status) => switch (status) {
  'open' => const StatusChip('pending', label: 'Under review'),
  'validated' => const StatusChip('approved', label: 'Action taken'),
  'dismissed' => const StatusChip('dismissed', label: 'No action'),
  _ => StatusChip(status),
};

/// Asks what happened and sends a report about [personId] to the administrators. Returns true when sent.
Future<bool> reportPerson(
  BuildContext context, {
  required int personId,
  required String name,
  int? conversationId,
}) async {
  final text = TextEditingController();
  String? category;
  String? error;
  final body = await showDialog<Map<String, dynamic>>(
    context: context,
    builder: (ctx) => StatefulBuilder(
      builder: (ctx, setState) => AlertDialog(
        title: Text('Report $name'),
        content: SizedBox(
          width: 480,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'MediTrust administrators read every report. The person you report does not see it. '
                  'If you two have a conversation on MediTrust, administrators can read all of it, documents '
                  'included, to judge your report. If you are in danger, call 123 (ambulance) or 122 (police).',
                ),
                const SizedBox(height: 12),
                const Text('What happened?', style: TextStyle(fontWeight: FontWeight.w600)),
                const SizedBox(height: 6),
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: [
                    for (final e in reportCategories.entries)
                      ChoiceChip(
                        label: Text(e.value),
                        selected: category == e.key,
                        onSelected: (_) => setState(() {
                          category = e.key;
                          error = null;
                        }),
                      ),
                  ],
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: text,
                  maxLines: 5,
                  maxLength: 2000,
                  decoration: InputDecoration(
                    labelText: 'Describe what happened',
                    hintText: 'When it happened, what was said or done',
                    border: const OutlineInputBorder(),
                    errorText: error,
                  ),
                ),
              ],
            ),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(
            onPressed: () {
              if (category == null) {
                setState(() => error = 'Choose what happened');
              } else if (text.text.trim().length < 10) {
                setState(() => error = 'Describe what happened in at least 10 characters');
              } else {
                Navigator.pop(ctx, {
                  'reported_id': personId,
                  'category': category,
                  'description': text.text.trim(),
                  'conversation_id': ?conversationId,
                });
              }
            },
            child: const Text('Send report'),
          ),
        ],
      ),
    ),
  );
  if (body == null || !context.mounted) return false;
  return runAction(context, () => api.post('/reports', body), success: 'Report sent. An administrator will review it.');
}

/// "Report" button for a profile, appointment or conversation. Hidden on a child's account used alone:
/// the guardian reports for them.
class ReportButton extends StatelessWidget {
  const ReportButton({
    super.key,
    required this.personId,
    required this.name,
    this.conversationId,
    this.label = 'Report',
  });
  final int personId;
  final String name;
  final int? conversationId;
  final String label;

  @override
  Widget build(BuildContext context) {
    if (!appState.canAct) return const SizedBox.shrink();
    return TextButton.icon(
      style: TextButton.styleFrom(foregroundColor: const Color(0xFFC62828)),
      icon: const Icon(Icons.flag_outlined),
      label: Text(label),
      onPressed: () => reportPerson(context, personId: personId, name: name, conversationId: conversationId),
    );
  }
}

/// The reports this account has sent and what became of them.
class MyReportsCard extends StatelessWidget {
  const MyReportsCard({super.key});

  @override
  Widget build(BuildContext context) {
    return AsyncView<List<Map<String, dynamic>>>(
      load: () async => asList(await api.get('/reports/mine')),
      builder: (context, list, reload) => Card(
        child: list.isEmpty
            ? ListTile(
                leading: const Icon(Icons.flag_outlined),
                title: const Text('You have not reported anyone.'),
                subtitle: Text(
                  appState.canAct
                      ? 'Use "Report" on a profile, an appointment or a conversation if someone behaves badly.'
                      : 'If someone behaves badly, tell your guardian: they can report it for you.',
                ),
              )
            : Column(
                children: [
                  for (final r in list)
                    ListTile(
                      leading: const Icon(Icons.flag_outlined),
                      title: Text('${asMap(r['reported'])['full_name']} · ${reportCategoryLabel(r['category'])}'),
                      subtitle: Text(
                        '${r['description']}\nSent ${fmtDateTime(r['created_at'])}'
                        '${r['by_guardian'] == true ? ' by your guardian' : ''}',
                        maxLines: 3,
                        overflow: TextOverflow.ellipsis,
                      ),
                      isThreeLine: true,
                      trailing: reportStatusChip('${r['status']}'),
                    ),
                ],
              ),
      ),
    );
  }
}
