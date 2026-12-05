import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../util.dart';
import '../widgets.dart';
import 'reports.dart';

/// One line about a user in the Users tab: role, email, and the phone, guardian and specialty when there are any.
String _userSummary(Map<String, dynamic> u) {
  final physician = u['physician'] == null ? null : asMap(u['physician']);
  return [
    '${humanize('${u['role']}')}${accountTag(u)}',
    '${u['email']}',
    if (u['phone'] != null) '${u['phone']}',
    if (u['guardian_email'] != null) 'guardian ${u['guardian_email']}',
    if (physician != null) '${physician['specialty']} (certs: ${physician['cert_status']})',
  ].join(' · ');
}

/// Whether the reported user has acknowledged the warning an administrator sent them, and when.
String _acknowledgement(Map<String, dynamic> warning) => warning['acknowledged_at'] == null
    ? 'not acknowledged yet'
    : 'acknowledged ${fmtDateTime(warning['acknowledged_at'])}';

class AdminHome extends StatelessWidget {
  const AdminHome({super.key});

  @override
  Widget build(BuildContext context) {
    return AppShell(
      title: 'Administrator',
      pages: [
        ShellPage('Dashboard', Icons.dashboard_outlined, (_) => const DashboardTab()),
        ShellPage('Reports', Icons.flag_outlined, (_) => const ReportsTab()),
        ShellPage('Identity', Icons.badge_outlined, (_) => const IdentityReviewTab()),
        ShellPage('Certificates', Icons.workspace_premium_outlined, (_) => const CertificationReviewTab()),
        ShellPage('Users', Icons.people_outline, (_) => const UsersTab()),
        ShellPage('Hospitals', Icons.local_hospital_outlined, (_) => const HospitalsTab()),
        ShellPage('Ledger', Icons.link, (_) => const LedgerTab()),
      ],
    );
  }
}

// ================================================================= dashboard
class DashboardTab extends StatelessWidget {
  const DashboardTab({super.key});

  Widget _stat(BuildContext context, String label, Object? value, IconData icon, {Color? color}) {
    return SizedBox(
      width: 220,
      child: Card(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Row(
            children: [
              Icon(icon, size: 32, color: color ?? Theme.of(context).colorScheme.primary),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('${value ?? 0}', style: Theme.of(context).textTheme.headlineSmall),
                    Text(label, style: const TextStyle(color: Colors.black54)),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _breakdown(String title, Map<String, dynamic> m) {
    return SizedBox(
      width: 320,
      child: Card(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: const TextStyle(fontWeight: FontWeight.w600)),
              const SizedBox(height: 8),
              if (m.isEmpty) const Text('None yet', style: TextStyle(color: Colors.black54)),
              for (final e in m.entries)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 3),
                  child: Row(children: [StatusChip(e.key), const Spacer(), Text('${e.value}')]),
                ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return AsyncView<Map<String, dynamic>>(
      load: () async => asMap(await api.get('/admin/stats')),
      builder: (context, s, reload) {
        final roles = asMap(s['users_by_role']);
        return PageBody(
          maxWidth: 1100,
          child: RefreshIndicator(
            onRefresh: () async => reload(),
            child: ListView(
              padding: const EdgeInsets.all(16),
              children: [
                Wrap(
                  spacing: 12,
                  runSpacing: 12,
                  children: [
                    _stat(
                      context,
                      'IDs waiting for review',
                      s['pending_identity_checks'],
                      Icons.badge,
                      color: const Color(0xFFB26A00),
                    ),
                    _stat(
                      context,
                      'Certificates waiting',
                      s['pending_certifications'],
                      Icons.workspace_premium,
                      color: const Color(0xFFB26A00),
                    ),
                    _stat(context, 'Open reports', s['open_reports'], Icons.flag, color: const Color(0xFFC62828)),
                    _stat(context, 'Patients', roles['patient'], Icons.person),
                    _stat(context, 'Physicians', roles['physician'], Icons.medical_services),
                    _stat(context, 'Hospitals', s['hospitals'], Icons.local_hospital),
                    _stat(context, 'Ledger entries', s['ledger_entries'], Icons.link),
                  ],
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 12,
                  runSpacing: 12,
                  children: [
                    _breakdown('Appointments', asMap(s['appointments_by_status'])),
                    _breakdown('Documents', asMap(s['documents_by_status'])),
                  ],
                ),
                const SizedBox(height: 12),
                const InfoBanner(
                  'Administrators verify identities and certifications, review reports, and manage '
                  'hospitals and accounts. They have no access to patients\' medical records; the only exception '
                  'is the conversation behind a report, and every reading of it is recorded in the ledger.',
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

// ================================================================= reports
class ReportsTab extends StatefulWidget {
  const ReportsTab({super.key});

  @override
  State<ReportsTab> createState() => _ReportsTabState();
}

class _ReportsTabState extends State<ReportsTab> {
  String _status = 'open';

  @override
  Widget build(BuildContext context) {
    return PageBody(
      maxWidth: 1100,
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.all(12),
            child: SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'open', label: Text('Waiting')),
                ButtonSegment(value: 'validated', label: Text('Validated')),
                ButtonSegment(value: 'dismissed', label: Text('Dismissed')),
                ButtonSegment(value: 'all', label: Text('All')),
              ],
              selected: {_status},
              onSelectionChanged: (s) => setState(() => _status = s.first),
            ),
          ),
          Expanded(
            child: AsyncView<List<Map<String, dynamic>>>(
              key: ValueKey(_status),
              load: () async => asList(await api.get('/admin/reports', {'status': _status})),
              builder: (context, list, reload) {
                if (list.isEmpty) return const EmptyState(icon: Icons.flag_outlined, text: 'No reports here.');
                return RefreshIndicator(
                  onRefresh: () async => reload(),
                  child: ListView(
                    padding: const EdgeInsets.all(12),
                    children: [for (final r in list) ReportCard(r, reload)],
                  ),
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

/// One report: who sent it, against whom, what it says, and what the administrator can do about it.
class ReportCard extends StatelessWidget {
  const ReportCard(this.r, this.reload, {super.key});
  final Map<String, dynamic> r;
  final VoidCallback reload;

  Widget _person(String role, Map<String, dynamic> u, {String? extra}) {
    final counts =
        '${u['warnings']} warning${u['warnings'] == 1 ? '' : 's'} · '
        '${u['reports_against']} report${u['reports_against'] == 1 ? '' : 's'} against';
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 70,
            child: Text(role, style: const TextStyle(color: Colors.black54)),
          ),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${u['full_name']} · ${humanize('${u['role']}')}${accountTag(u)}',
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
                Text('${u['email']} · $counts', style: const TextStyle(color: Colors.black54, fontSize: 13)),
                if (extra != null) Text(extra, style: const TextStyle(color: Color(0xFF6A1B9A), fontSize: 13)),
              ],
            ),
          ),
          if (u['status'] == 'blocked') const StatusChip('blocked'),
        ],
      ),
    );
  }

  Future<void> _validate(BuildContext context, Map<String, dynamic> reported) async {
    final warning = TextEditingController();
    final note = TextEditingController();
    String? error;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setState) => AlertDialog(
          title: Text('Validate and warn ${reported['full_name']}'),
          content: SizedBox(
            width: 480,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Text(
                  'The warning is shown to the user the next time they open MediTrust, and they must '
                  'acknowledge it. It does not name who reported them.',
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: warning,
                  maxLines: 4,
                  maxLength: 1000,
                  decoration: InputDecoration(
                    labelText: 'Warning shown to the user',
                    border: const OutlineInputBorder(),
                    errorText: error,
                  ),
                ),
                TextField(
                  controller: note,
                  maxLines: 2,
                  decoration: const InputDecoration(
                    labelText: 'Note for administrators (optional)',
                    border: OutlineInputBorder(),
                  ),
                ),
              ],
            ),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            FilledButton(
              onPressed: () {
                if (warning.text.trim().length < 10) {
                  setState(() => error = 'Write at least 10 characters');
                  return;
                }
                Navigator.pop(ctx, true);
              },
              child: const Text('Validate and warn'),
            ),
          ],
        ),
      ),
    );
    if (ok != true || !context.mounted) return;
    final body = {'warning': warning.text.trim(), if (note.text.trim().isNotEmpty) 'note': note.text.trim()};
    if (await runAction(
      context,
      () => api.post('/admin/reports/${r['id']}/validate', body),
      success: 'Report validated; ${reported['full_name']} will see the warning',
    )) {
      reload();
    }
  }

  @override
  Widget build(BuildContext context) {
    final reporter = asMap(r['reporter']);
    final reported = asMap(r['reported']);
    final guardian = r['filed_by_guardian'] == null ? null : asMap(r['filed_by_guardian']);
    final warning = r['warning'] == null ? null : asMap(r['warning']);
    final open = r['status'] == 'open';
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.flag, color: Color(0xFFC62828)),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    '#${r['id']} · ${reportCategoryLabel(r['category'])}',
                    style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 16),
                  ),
                ),
                reportStatusChip('${r['status']}'),
              ],
            ),
            Text('Sent ${fmtDateTime(r['created_at'])}', style: const TextStyle(color: Colors.black54)),
            const SizedBox(height: 8),
            _person(
              'From',
              reporter,
              extra: guardian == null
                  ? null
                  : 'Filed by their guardian ${guardian['full_name']} (${guardian['email']})',
            ),
            _person('Against', reported),
            const SizedBox(height: 8),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(color: const Color(0xFFF5F5F5), borderRadius: BorderRadius.circular(8)),
              child: Text('${r['description']}'),
            ),
            if (r['conversation_id'] != null)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  r['filed_from_conversation'] == true
                      ? 'Sent from their conversation.'
                      : 'These two people have a conversation on MediTrust.',
                  style: const TextStyle(color: Colors.black54, fontSize: 13),
                ),
              ),
            if (!open) ...[
              const SizedBox(height: 8),
              Text(
                '${r['status'] == 'validated' ? 'Validated' : 'Dismissed'} by '
                '${asMap(r['reviewed_by'] ?? <String, dynamic>{})['full_name'] ?? 'an administrator'} '
                'on ${fmtDateTime(r['reviewed_at'])}'
                '${r['admin_note'] != null ? '. Note: ${r['admin_note']}' : ''}',
              ),
            ],
            if (warning != null)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text('Warning sent: "${warning['message']}" · ${_acknowledgement(warning)}'),
              ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                if (r['conversation_id'] != null)
                  OutlinedButton.icon(
                    icon: const Icon(Icons.forum_outlined),
                    label: const Text('Read conversation'),
                    onPressed: () => Navigator.of(
                      context,
                    ).push(MaterialPageRoute<void>(builder: (_) => ReportConversationScreen(reportId: r['id'] as int))),
                  ),
                if (open) ...[
                  FilledButton.icon(
                    icon: const Icon(Icons.gavel),
                    label: const Text('Validate and warn'),
                    onPressed: () => _validate(context, reported),
                  ),
                  OutlinedButton.icon(
                    icon: const Icon(Icons.do_not_disturb_alt),
                    label: const Text('Dismiss'),
                    onPressed: () async {
                      final note = await askText(
                        context,
                        'Dismiss report',
                        'Note for administrators (optional)',
                        required: false,
                        ok: 'Dismiss',
                      );
                      if (note == null || !context.mounted) return;
                      if (await runAction(
                        context,
                        () => api.post('/admin/reports/${r['id']}/dismiss', {if (note.isNotEmpty) 'note': note}),
                        success: 'Report dismissed',
                      )) {
                        reload();
                      }
                    },
                  ),
                ],
                if (reported['status'] != 'blocked')
                  OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(foregroundColor: const Color(0xFFC62828)),
                    icon: const Icon(Icons.block),
                    label: Text('Block ${reported['full_name']}'),
                    onPressed: () async {
                      final ok = await confirmDialog(
                        context,
                        'Block ${reported['full_name']}?',
                        'They can no longer log in or use the app. You can unblock them from the Users tab.',
                        ok: 'Block',
                      );
                      if (!ok || !context.mounted) return;
                      if (await runAction(
                        context,
                        () => api.post('/admin/users/${reported['id']}/block'),
                        success: 'User blocked',
                      )) {
                        reload();
                      }
                    },
                  ),
                TextButton.icon(
                  icon: const Icon(Icons.delete_outline),
                  label: const Text('Delete report'),
                  onPressed: () async {
                    final ok = await confirmDialog(
                      context,
                      'Delete report #${r['id']}?',
                      'The report is removed for good. A warning already sent stays on the user\'s account, and the '
                          'ledger records that the report was deleted.',
                      ok: 'Delete',
                    );
                    if (!ok || !context.mounted) return;
                    if (await runAction(
                      context,
                      () => api.delete('/admin/reports/${r['id']}'),
                      success: 'Report deleted',
                    )) {
                      reload();
                    }
                  },
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

/// The whole conversation between the two people in a report, read-only. Opening it is written to the ledger.
class ReportConversationScreen extends StatelessWidget {
  const ReportConversationScreen({super.key, required this.reportId});
  final int reportId;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text('Report #$reportId · conversation')),
      body: AsyncView<Map<String, dynamic>>(
        load: () async => asMap(await api.get('/admin/reports/$reportId/conversation')),
        builder: (context, data, reload) {
          final c = asMap(data['conversation']);
          final patient = asMap(c['patient']);
          final physician = asMap(c['physician']);
          final messages = asList(data['messages']);
          return PageBody(
            maxWidth: 820,
            child: ListView(
              padding: const EdgeInsets.all(12),
              children: [
                InfoBanner(
                  'Conversation between ${patient['full_name']}${accountTag(patient)} (patient) and '
                  '${physician['full_name']}${physician['specialty'] != null ? ', ${physician['specialty']}' : ''} '
                  '(physician). It may hold medical information: read it only to judge the report. Your reading is '
                  'recorded in the ledger.',
                  icon: Icons.privacy_tip_outlined,
                  color: const Color(0xFFB26A00),
                ),
                if (messages.isEmpty) const EmptyState(icon: Icons.forum_outlined, text: 'No messages.'),
                for (final m in messages) _AdminBubble(m, reportId: reportId, patient: patient, physician: physician),
              ],
            ),
          );
        },
      ),
    );
  }
}

class _AdminBubble extends StatelessWidget {
  const _AdminBubble(this.m, {required this.reportId, required this.patient, required this.physician});
  final Map<String, dynamic> m;
  final int reportId;
  final Map<String, dynamic> patient;
  final Map<String, dynamic> physician;

  @override
  Widget build(BuildContext context) {
    final fromPatient = m['sender'] == 'patient';
    final who = fromPatient ? patient['full_name'] : physician['full_name'];
    final file = m['file'] == null ? null : asMap(m['file']);
    return Align(
      alignment: fromPatient ? Alignment.centerLeft : Alignment.centerRight,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 560),
        child: Container(
          margin: const EdgeInsets.symmetric(vertical: 4),
          padding: const EdgeInsets.all(10),
          decoration: BoxDecoration(
            color: fromPatient ? const Color(0xFFF1F3F4) : const Color(0xFFE3EAF6),
            borderRadius: BorderRadius.circular(10),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                '$who${m['by_guardian'] != null ? ' (written by the guardian ${m['by_guardian']})' : ''}'
                ' · ${fmtDateTime(m['created_at'])}',
                style: const TextStyle(fontSize: 12, color: Colors.black54),
              ),
              if ('${m['text']}'.isNotEmpty)
                Padding(padding: const EdgeInsets.only(top: 4), child: Text('${m['text']}')),
              if (file != null) ...[
                const SizedBox(height: 6),
                Text('Document: ${file['name']}', style: const TextStyle(fontWeight: FontWeight.w600)),
                const SizedBox(height: 4),
                AuthImage('/admin/reports/$reportId/files/${m['id']}', height: 220),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

// ================================================================= identity checks
class IdentityReviewTab extends StatefulWidget {
  const IdentityReviewTab({super.key});

  @override
  State<IdentityReviewTab> createState() => _IdentityReviewTabState();
}

class _IdentityReviewTabState extends State<IdentityReviewTab> {
  String _status = 'pending_admin';

  @override
  Widget build(BuildContext context) {
    return PageBody(
      maxWidth: 1100,
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.all(12),
            child: SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'pending_admin', label: Text('Waiting')),
                ButtonSegment(value: 'approved', label: Text('Approved')),
                ButtonSegment(value: 'auto_approved', label: Text('Auto-approved')),
                ButtonSegment(value: 'rejected', label: Text('Rejected')),
              ],
              selected: {_status},
              onSelectionChanged: (s) => setState(() => _status = s.first),
            ),
          ),
          Expanded(
            child: AsyncView<List<Map<String, dynamic>>>(
              key: ValueKey(_status),
              load: () async => asList(await api.get('/admin/identity-checks', {'status': _status})),
              builder: (context, list, reload) {
                if (list.isEmpty) return const EmptyState(icon: Icons.inbox_outlined, text: 'Nothing here.');
                return ListView(
                  padding: const EdgeInsets.all(12),
                  children: [for (final c in list) _IdentityCard(c, reload)],
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

class _IdentityCard extends StatelessWidget {
  const _IdentityCard(this.c, this.reload);
  final Map<String, dynamic> c;
  final VoidCallback reload;

  @override
  Widget build(BuildContext context) {
    final u = asMap(c['user']);
    final checks = Map<String, dynamic>.from((c['checks'] ?? <String, dynamic>{}) as Map);
    final match = c['ocr_number'] != null && c['ocr_number'] == c['national_id_entered'];
    final info = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                '${u['full_name']} · ${humanize('${u['role']}')}',
                style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 16),
              ),
            ),
            StatusChip('${c['status']}'),
          ],
        ),
        Text('${u['email']} · uploaded ${fmtDateTime(c['created_at'])}', style: const TextStyle(color: Colors.black54)),
        const SizedBox(height: 10),
        Text('Entered number:  ${c['national_id_entered']}'),
        Text(
          'OCR read:            ${c['ocr_number'] ?? 'not found'}',
          style: TextStyle(
            color: match ? const Color(0xFF2E7D32) : const Color(0xFFC62828),
            fontWeight: FontWeight.w600,
          ),
        ),
        const SizedBox(height: 6),
        Row(children: [const Text('OCR confidence  '), ConfidenceBar(toDouble(c['confidence']))]),
        const SizedBox(height: 6),
        for (final e in checks.entries)
          if (e.value is bool)
            Row(
              children: [
                Icon(
                  e.value == true ? Icons.check_circle : Icons.cancel,
                  size: 16,
                  color: e.value == true ? const Color(0xFF2E7D32) : const Color(0xFFC62828),
                ),
                const SizedBox(width: 6),
                Text(humanize(e.key)),
              ],
            ),
        if ((checks['structure_errors'] as List?)?.isNotEmpty == true)
          Text(
            'Structure: ${(checks['structure_errors'] as List).join(', ')}',
            style: const TextStyle(color: Color(0xFFC62828)),
          ),
        if (c['reason'] != null) Text('Reason: ${c['reason']}'),
        if (c['status'] == 'pending_admin') ...[
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            children: [
              FilledButton.icon(
                icon: const Icon(Icons.check),
                label: const Text('Approve'),
                onPressed: () async {
                  if (await runAction(
                    context,
                    () => api.post('/admin/identity-checks/${c['id']}/approve'),
                    success: 'Identity approved',
                  )) {
                    reload();
                  }
                },
              ),
              OutlinedButton.icon(
                icon: const Icon(Icons.close),
                label: const Text('Reject'),
                onPressed: () async {
                  final r = await askText(context, 'Reject ID', 'Reason shown to the user', ok: 'Reject');
                  if (r == null || !context.mounted) return;
                  if (await runAction(
                    context,
                    () => api.post('/admin/identity-checks/${c['id']}/reject', {'reason': r}),
                    success: 'Identity rejected',
                  )) {
                    reload();
                  }
                },
              ),
            ],
          ),
        ],
      ],
    );
    final image = AuthImage('/files/identity/${c['id']}', height: 220);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: LayoutBuilder(
          builder: (context, box) {
            if (box.maxWidth > 760) {
              return Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  SizedBox(width: 380, child: image),
                  const SizedBox(width: 16),
                  Expanded(child: info),
                ],
              );
            }
            return Column(children: [image, const SizedBox(height: 12), info]);
          },
        ),
      ),
    );
  }
}

// ================================================================= certifications
class CertificationReviewTab extends StatefulWidget {
  const CertificationReviewTab({super.key});

  @override
  State<CertificationReviewTab> createState() => _CertificationReviewTabState();
}

class _CertificationReviewTabState extends State<CertificationReviewTab> {
  String _status = 'pending';

  @override
  Widget build(BuildContext context) {
    return PageBody(
      maxWidth: 1100,
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.all(12),
            child: SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'pending', label: Text('Waiting')),
                ButtonSegment(value: 'approved', label: Text('Approved')),
                ButtonSegment(value: 'rejected', label: Text('Rejected')),
              ],
              selected: {_status},
              onSelectionChanged: (s) => setState(() => _status = s.first),
            ),
          ),
          Expanded(
            child: AsyncView<List<Map<String, dynamic>>>(
              key: ValueKey(_status),
              load: () async => asList(await api.get('/admin/certifications', {'status': _status})),
              builder: (context, list, reload) {
                if (list.isEmpty) return const EmptyState(icon: Icons.inbox_outlined, text: 'Nothing here.');
                return ListView(
                  padding: const EdgeInsets.all(12),
                  children: [
                    for (final c in list)
                      Card(
                        child: Padding(
                          padding: const EdgeInsets.all(12),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Row(
                                children: [
                                  Expanded(
                                    child: Text(
                                      '${asMap(c['physician'])['full_name']} · ${asMap(c['physician'])['specialty']}',
                                      style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 16),
                                    ),
                                  ),
                                  StatusChip('${c['status']}'),
                                ],
                              ),
                              Text(
                                '${c['title']} · ${c['filename']} · ${fmtDateTime(c['created_at'])}',
                                style: const TextStyle(color: Colors.black54),
                              ),
                              if (c['reason'] != null) Text('Reason: ${c['reason']}'),
                              const SizedBox(height: 8),
                              if ('${c['filename']}'.isNotEmpty)
                                AuthImage('/files/certification/${c['id']}', height: 260),
                              if (c['status'] == 'pending') ...[
                                const SizedBox(height: 8),
                                Wrap(
                                  spacing: 8,
                                  children: [
                                    FilledButton.icon(
                                      icon: const Icon(Icons.check),
                                      label: const Text('Approve'),
                                      onPressed: () async {
                                        if (await runAction(
                                          context,
                                          () => api.post('/admin/certifications/${c['id']}/approve'),
                                          success: 'Certificate approved; the physician is now searchable',
                                        )) {
                                          reload();
                                        }
                                      },
                                    ),
                                    OutlinedButton.icon(
                                      icon: const Icon(Icons.close),
                                      label: const Text('Reject'),
                                      onPressed: () async {
                                        final r = await askText(context, 'Reject certificate', 'Reason', ok: 'Reject');
                                        if (r == null || !context.mounted) return;
                                        if (await runAction(
                                          context,
                                          () => api.post('/admin/certifications/${c['id']}/reject', {'reason': r}),
                                          success: 'Certificate rejected',
                                        )) {
                                          reload();
                                        }
                                      },
                                    ),
                                  ],
                                ),
                              ],
                            ],
                          ),
                        ),
                      ),
                  ],
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

// ================================================================= users
class UsersTab extends StatefulWidget {
  const UsersTab({super.key});

  @override
  State<UsersTab> createState() => _UsersTabState();
}

class _UsersTabState extends State<UsersTab> {
  final _q = TextEditingController();
  String _role = '';
  int _version = 0;

  @override
  Widget build(BuildContext context) {
    return PageBody(
      maxWidth: 1100,
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.all(12),
            child: Wrap(
              spacing: 12,
              runSpacing: 12,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                SizedBox(
                  width: 280,
                  child: TextField(
                    controller: _q,
                    onSubmitted: (_) => setState(() => _version++),
                    decoration: const InputDecoration(
                      labelText: 'Search name, email or phone',
                      isDense: true,
                      prefixIcon: Icon(Icons.search),
                    ),
                  ),
                ),
                SegmentedButton<String>(
                  segments: const [
                    ButtonSegment(value: '', label: Text('All')),
                    ButtonSegment(value: 'patient', label: Text('Patients')),
                    ButtonSegment(value: 'physician', label: Text('Physicians')),
                    ButtonSegment(value: 'admin', label: Text('Admins')),
                  ],
                  selected: {_role},
                  onSelectionChanged: (s) => setState(() {
                    _role = s.first;
                    _version++;
                  }),
                ),
              ],
            ),
          ),
          Expanded(
            child: AsyncView<List<Map<String, dynamic>>>(
              key: ValueKey(_version),
              load: () async => asList(await api.get('/admin/users', {'q': _q.text.trim(), 'role': _role})),
              builder: (context, list, reload) {
                if (list.isEmpty) return const EmptyState(icon: Icons.person_off_outlined, text: 'No users found.');
                return ListView(
                  padding: const EdgeInsets.all(12),
                  children: [
                    for (final u in list)
                      Card(
                        child: ListTile(
                          leading: Icon(
                            u['role'] == 'physician'
                                ? Icons.medical_services_outlined
                                : u['role'] == 'admin'
                                ? Icons.admin_panel_settings_outlined
                                : Icons.person_outline,
                          ),
                          title: Text('${u['full_name']}'),
                          subtitle: Text(_userSummary(u)),
                          trailing: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              StatusChip('${u['status']}'),
                              if (u['role'] != 'admin')
                                PopupMenuButton<String>(
                                  onSelected: (v) async {
                                    if (v == 'block') {
                                      final ok = await confirmDialog(
                                        context,
                                        'Block ${u['full_name']}?',
                                        'The user can no longer log in or use the app.',
                                        ok: 'Block',
                                      );
                                      if (!ok || !context.mounted) return;
                                    }
                                    if (!context.mounted) return;
                                    if (await runAction(
                                      context,
                                      () => api.post('/admin/users/${u['id']}/$v'),
                                      success: v == 'block' ? 'User blocked' : 'User unblocked',
                                    )) {
                                      reload();
                                    }
                                  },
                                  itemBuilder: (_) => [
                                    if (u['status'] != 'blocked')
                                      const PopupMenuItem(value: 'block', child: Text('Block')),
                                    if (u['status'] == 'blocked')
                                      const PopupMenuItem(value: 'unblock', child: Text('Unblock')),
                                  ],
                                ),
                            ],
                          ),
                        ),
                      ),
                  ],
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

// ================================================================= hospitals
class HospitalsTab extends StatelessWidget {
  const HospitalsTab({super.key});

  Future<void> _edit(BuildContext context, VoidCallback reload, [Map<String, dynamic>? h]) async {
    final name = TextEditingController(text: '${h?['name'] ?? ''}');
    final city = TextEditingController(text: '${h?['city'] ?? ''}');
    final address = TextEditingController(text: '${h?['address'] ?? ''}');
    final rooms = TextEditingController(text: h == null ? 'Clinic 1, Clinic 2' : '');
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(h == null ? 'Add hospital' : 'Edit hospital'),
        content: SizedBox(
          width: 440,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextField(
                controller: name,
                decoration: const InputDecoration(labelText: 'Name'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: city,
                decoration: const InputDecoration(labelText: 'City'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: address,
                decoration: const InputDecoration(labelText: 'Address'),
              ),
              if (h == null) ...[
                const SizedBox(height: 8),
                TextField(
                  controller: rooms,
                  decoration: const InputDecoration(labelText: 'Rooms (comma separated)'),
                ),
              ],
            ],
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
        ],
      ),
    );
    if (ok != true || !context.mounted) return;
    final body = {
      'name': name.text.trim(),
      'city': city.text.trim(),
      'address': address.text.trim(),
      'rooms': rooms.text.split(',').map((r) => r.trim()).where((r) => r.isNotEmpty).toList(),
    };
    if (await runAction(
      context,
      () => h == null ? api.post('/admin/hospitals', body) : api.put('/admin/hospitals/${h['id']}', body),
      success: 'Saved',
    )) {
      reload();
    }
  }

  @override
  Widget build(BuildContext context) {
    return AsyncView<List<Map<String, dynamic>>>(
      load: () async => asList(await api.get('/hospitals')),
      builder: (context, list, reload) => PageBody(
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Row(
              children: [
                const Expanded(child: Text('Physicians choose their working rooms and times from these hospitals.')),
                FilledButton.icon(
                  onPressed: () => _edit(context, reload),
                  icon: const Icon(Icons.add),
                  label: const Text('Add hospital'),
                ),
              ],
            ),
            const SizedBox(height: 12),
            if (list.isEmpty) const EmptyState(icon: Icons.local_hospital_outlined, text: 'No hospitals yet.'),
            for (final h in list)
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              '${h['name']}',
                              style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 16),
                            ),
                          ),
                          IconButton(
                            tooltip: 'Edit',
                            icon: const Icon(Icons.edit_outlined),
                            onPressed: () => _edit(context, reload, h),
                          ),
                          IconButton(
                            tooltip: 'Delete',
                            icon: const Icon(Icons.delete_outline),
                            onPressed: () async {
                              final ok = await confirmDialog(
                                context,
                                'Delete ${h['name']}?',
                                'This cannot be undone.',
                                ok: 'Delete',
                              );
                              if (ok && context.mounted) {
                                if (await runAction(
                                  context,
                                  () => api.delete('/admin/hospitals/${h['id']}'),
                                  success: 'Deleted',
                                )) {
                                  reload();
                                }
                              }
                            },
                          ),
                        ],
                      ),
                      Text('${h['address']}, ${h['city']}', style: const TextStyle(color: Colors.black54)),
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 6,
                        runSpacing: 6,
                        children: [
                          for (final r in asList(h['rooms']))
                            InputChip(
                              label: Text('${r['name']}'),
                              onDeleted: () async {
                                if (await runAction(
                                  context,
                                  () => api.delete('/admin/rooms/${r['id']}'),
                                  success: 'Room removed',
                                )) {
                                  reload();
                                }
                              },
                            ),
                          ActionChip(
                            avatar: const Icon(Icons.add, size: 18),
                            label: const Text('Room'),
                            onPressed: () async {
                              final n = await askText(context, 'Add room', 'Room name', ok: 'Add');
                              if (n == null || !context.mounted) return;
                              if (await runAction(
                                context,
                                () => api.post('/admin/hospitals/${h['id']}/rooms', {'name': n}),
                              )) {
                                reload();
                              }
                            },
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

// ================================================================= ledger
class LedgerTab extends StatelessWidget {
  const LedgerTab({super.key});

  @override
  Widget build(BuildContext context) {
    return AsyncView<List<dynamic>>(
      load: () => Future.wait<dynamic>([
        api.get('/admin/ledger/verify'),
        api.get('/admin/ledger', {'limit': '300'}),
      ]),
      builder: (context, data, reload) {
        final v = asMap(data[0]);
        final entries = asList(data[1]);
        final valid = v['valid'] == true;
        return PageBody(
          maxWidth: 1100,
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              InfoBanner(
                valid
                    ? 'Hash chain intact: ${v['checked']} entries verified. Each entry stores the SHA-256 hash of the previous one.'
                    : 'Hash chain broken at entry #${v['broken_at']}. The audit trail has been altered.',
                icon: valid ? Icons.verified : Icons.gpp_bad,
                color: valid ? const Color(0xFF2E7D32) : const Color(0xFFC62828),
              ),
              Align(
                alignment: Alignment.centerLeft,
                child: OutlinedButton.icon(
                  onPressed: reload,
                  icon: const Icon(Icons.refresh),
                  label: const Text('Verify again'),
                ),
              ),
              const SizedBox(height: 8),
              Card(
                child: Column(
                  children: [
                    for (final e in entries)
                      ListTile(
                        dense: true,
                        leading: Text('#${e['id']}', style: const TextStyle(fontWeight: FontWeight.w600)),
                        title: Text(
                          '${e['event_type']}  ·  actor ${e['actor_id'] ?? 'system'}  ·  subject ${e['subject_id'] ?? '-'}',
                        ),
                        subtitle: Text(
                          '${fmtDateTime(e['created_at'])} · ${'${e['entry_hash']}'.substring(0, 16)}... · ${e['details']}',
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                  ],
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}
