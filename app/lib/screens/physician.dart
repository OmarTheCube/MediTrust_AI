import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../state.dart';
import '../util.dart';
import '../widgets.dart';
import 'messages.dart';
import 'reports.dart';
import 'shared.dart';

class PhysicianHome extends StatelessWidget {
  const PhysicianHome({super.key});

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(listenable: appState, builder: (context, _) => _build(context));
  }

  Widget _build(BuildContext context) {
    final approved = appState.physicianApproved;
    final certStatus = '${appState.physician?['cert_status'] ?? 'none'}';
    final banner = approved
        ? null
        : InfoBanner(
            certStatus == 'pending'
                ? 'Your certifications are waiting for an administrator. You will appear in search and can '
                      'review documents once they are approved.'
                : 'Upload your medical certifications (Profile tab). Patients can find you only after an '
                      'administrator approves them.',
            icon: Icons.hourglass_top,
            color: const Color(0xFFB26A00),
          );
    return AppShell(
      title: 'Physician',
      banner: banner,
      pages: [
        ShellPage('Appointments', Icons.event, (_) => const PhysicianAppointmentsTab()),
        ShellPage('Messages', Icons.forum_outlined, (_) => const ConversationsTab()),
        ShellPage('Review queue', Icons.fact_check_outlined, (_) => const ReviewQueueTab()),
        ShellPage('Conflicts', Icons.compare_arrows, (_) => const ConflictsTab()),
        ShellPage('Schedule', Icons.calendar_month, (_) => const ScheduleTab()),
        ShellPage('Profile', Icons.badge_outlined, (_) => const PhysicianProfileTab()),
      ],
    );
  }
}

// ================================================================= appointments
class PhysicianAppointmentsTab extends StatefulWidget {
  const PhysicianAppointmentsTab({super.key});

  @override
  State<PhysicianAppointmentsTab> createState() => _PhysicianAppointmentsTabState();
}

class _PhysicianAppointmentsTabState extends State<PhysicianAppointmentsTab> {
  String _filter = 'requested';

  @override
  Widget build(BuildContext context) {
    return PageBody(
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.all(12),
            child: SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'requested', label: Text('Requests')),
                ButtonSegment(value: 'accepted', label: Text('Accepted')),
                ButtonSegment(value: 'completed', label: Text('Completed')),
                ButtonSegment(value: 'cancelled,rejected', label: Text('Closed')),
              ],
              selected: {_filter},
              onSelectionChanged: (s) => setState(() => _filter = s.first),
            ),
          ),
          Expanded(
            child: AsyncView<List<Map<String, dynamic>>>(
              key: ValueKey(_filter),
              load: () async => asList(await api.get('/appointments', {'status': _filter})),
              builder: (context, list, reload) {
                if (list.isEmpty) {
                  return const EmptyState(icon: Icons.event_busy, text: 'No appointments in this list.');
                }
                final sorted = [...list]
                  ..sort((a, b) => '${asMap(a['slot'])['start']}'.compareTo('${asMap(b['slot'])['start']}'));
                return RefreshIndicator(
                  onRefresh: () async => reload(),
                  child: ListView(
                    padding: const EdgeInsets.all(12),
                    children: [for (final a in sorted) _PhysicianAppointmentCard(a, reload)],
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

class _PhysicianAppointmentCard extends StatelessWidget {
  const _PhysicianAppointmentCard(this.a, this.reload);
  final Map<String, dynamic> a;
  final VoidCallback reload;

  Future<void> _act(BuildContext context, String action, {bool askNote = false, String? success}) async {
    String note = '';
    if (askNote) {
      final n = await askText(
        context,
        '${humanize(action)} appointment',
        'Note to the patient (optional)',
        required: false,
        ok: humanize(action),
      );
      if (n == null) return;
      note = n;
    }
    if (!context.mounted) return;
    if (await runAction(
      context,
      () => api.post('/appointments/${a['id']}/$action', {'note': note}),
      success: success,
    )) {
      reload();
    }
  }

  @override
  Widget build(BuildContext context) {
    final slot = asMap(a['slot']);
    final h = asMap(slot['hospital']);
    final p = asMap(a['patient']);
    final status = '${a['status']}';
    final hasConsent = status == 'requested' || status == 'accepted';
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    '${p['full_name']}${accountTag(p)}${p['gender'] != null ? ' · ${p['gender']}' : ''}'
                    '${p['birth_date'] != null ? ' · born ${p['birth_date']}' : ''}',
                    style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 16),
                  ),
                ),
                StatusChip(status),
              ],
            ),
            const SizedBox(height: 4),
            Text('${fmtDateTime(slot['start'])} · ${h['name']}, ${asMap(slot['room'])['name']}'),
            if ('${a['reason']}'.isNotEmpty)
              Text('Reason: ${a['reason']}', style: const TextStyle(color: Colors.black54)),
            if (a['note'] != null) Text('Note: ${a['note']}', style: const TextStyle(color: Colors.black54)),
            if (a['rating'] != null) Text('Patient rating: ${asMap(a['rating'])['stars']} ★'),
            Wrap(
              spacing: 8,
              children: [
                if (hasConsent)
                  TextButton.icon(
                    icon: const Icon(Icons.folder_shared_outlined),
                    label: const Text('Patient record'),
                    onPressed: () => Navigator.of(context).push(
                      MaterialPageRoute<void>(builder: (_) => PatientRecordScreen(p['id'] as int, '${p['full_name']}')),
                    ),
                  ),
                if (status == 'requested') ...[
                  FilledButton.icon(
                    icon: const Icon(Icons.check),
                    label: const Text('Accept'),
                    onPressed: () => _act(context, 'accept', success: 'Appointment accepted'),
                  ),
                  OutlinedButton.icon(
                    icon: const Icon(Icons.close),
                    label: const Text('Reject'),
                    onPressed: () => _act(context, 'reject', askNote: true, success: 'Appointment rejected'),
                  ),
                ],
                if (status == 'accepted') ...[
                  FilledButton.icon(
                    icon: const Icon(Icons.task_alt),
                    label: const Text('Mark completed'),
                    onPressed: () async {
                      final ok = await confirmDialog(
                        context,
                        'Finish appointment?',
                        'Your access to this patient\'s records ends when the appointment is completed.',
                        ok: 'Complete',
                      );
                      if (ok && context.mounted) await _act(context, 'complete', success: 'Appointment completed');
                    },
                  ),
                  OutlinedButton.icon(
                    icon: const Icon(Icons.cancel_outlined),
                    label: const Text('Cancel'),
                    onPressed: () => _act(context, 'cancel', askNote: true, success: 'Appointment cancelled'),
                  ),
                ],
                ReportButton(personId: p['id'] as int, name: '${p['full_name']}'),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

/// Consent-checked view of a patient's evidence-based profile.
class PatientRecordScreen extends StatelessWidget {
  const PatientRecordScreen(this.patientId, this.name, {super.key});
  final int patientId;
  final String name;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(name)),
      body: AsyncView<Map<String, dynamic>>(
        load: () async => asMap(await api.get('/patients/$patientId/profile')),
        builder: (context, p, reload) {
          final docs = asList(p['documents'] ?? <dynamic>[]);
          return PageBody(
            child: ProfileView(
              p,
              header: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const InfoBanner('You can see this record because the patient gave consent. Every view is logged.'),
                  SectionTitle('Documents (${docs.length})'),
                  Card(
                    child: Column(
                      children: [
                        for (final d in docs)
                          ListTile(
                            dense: true,
                            leading: const Icon(Icons.description_outlined),
                            title: Text('${d['filename']}'),
                            subtitle: Text(
                              '${docTypeLabels['${d['doc_type']}'] ?? '-'} · ${fmtDateTime(d['created_at'])}',
                            ),
                            trailing: StatusChip('${d['status']}'),
                            onTap: () => Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => Scaffold(
                                  appBar: AppBar(title: Text('${d['filename']}')),
                                  body: AsyncView<Map<String, dynamic>>(
                                    load: () async => asMap(await api.get('/documents/${d['id']}')),
                                    builder: (context, doc, _) => PageBody(child: DocumentDetail(doc)),
                                  ),
                                ),
                              ),
                            ),
                          ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );
  }
}

// ================================================================= review queue
class ReviewQueueTab extends StatelessWidget {
  const ReviewQueueTab({super.key});

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(listenable: appState, builder: (context, _) => _build(context));
  }

  Widget _build(BuildContext context) {
    if (!appState.physicianApproved) {
      return const EmptyState(icon: Icons.lock_outline, text: 'Available after your certifications are approved.');
    }
    return AsyncView<List<Map<String, dynamic>>>(
      load: () async => asList(await api.get('/review/queue')),
      builder: (context, list, reload) {
        if (list.isEmpty) {
          return EmptyState(
            icon: Icons.inbox_outlined,
            text: 'No ${appState.physician?['specialty']} documents are waiting for review.',
            action: OutlinedButton.icon(
              onPressed: reload,
              icon: const Icon(Icons.refresh),
              label: const Text('Refresh'),
            ),
          );
        }
        return PageBody(
          child: RefreshIndicator(
            onRefresh: () async => reload(),
            child: ListView(
              padding: const EdgeInsets.all(12),
              children: [
                InfoBanner(
                  'Documents in ${appState.physician?['specialty']} with values below the confidence threshold, '
                  'critical values, correction requests, or audit samples. You see only the document under review.',
                ),
                for (final d in list)
                  Card(
                    child: ListTile(
                      leading: const Icon(Icons.fact_check_outlined),
                      title: Text('${d['patient_name']} · ${d['filename']}'),
                      subtitle: Text(
                        [
                          docTypeLabels['${d['doc_type']}'] ?? '-',
                          '${d['pending_count']} pending',
                          if ((d['audit_count'] as int? ?? 0) > 0) '${d['audit_count']} audit sample',
                          if (d['correction_requested'] == true) 'correction requested',
                          fmtDateTime(d['created_at']),
                        ].join(' · '),
                      ),
                      trailing: const Icon(Icons.chevron_right),
                      onTap: () async {
                        await Navigator.of(
                          context,
                        ).push(MaterialPageRoute<void>(builder: (_) => ReviewDocumentScreen(d['id'] as int)));
                        reload();
                      },
                    ),
                  ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class ReviewDocumentScreen extends StatelessWidget {
  const ReviewDocumentScreen(this.id, {super.key});
  final int id;

  Future<void> _decide(BuildContext context, Map<String, dynamic> e, String action, VoidCallback reload) async {
    final body = <String, dynamic>{'action': action};
    if (action == 'reject') {
      final r = await askText(context, 'Reject "${e['label']}"', 'Reason', maxLines: 2, ok: 'Reject');
      if (r == null) return;
      body['reason'] = r;
    } else if (action == 'edit') {
      final v = await askText(
        context,
        'Correct "${e['label']}"',
        'Value as written in the document',
        initial: '${e['value']}',
        ok: 'Save and verify',
      );
      if (v == null) return;
      body['value'] = v;
      body['reason'] = 'Corrected against the original document';
    }
    if (!context.mounted) return;
    if (await runAction(context, () => api.post('/review/elements/${e['id']}', body))) reload();
  }

  Future<void> _addField(BuildContext context, VoidCallback reload) async {
    final attr = TextEditingController();
    final label = TextEditingController();
    final value = TextEditingController();
    final unit = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Add a value the reader missed'),
        content: SizedBox(
          width: 420,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextField(
                controller: attr,
                decoration: const InputDecoration(
                  labelText: 'Attribute code',
                  helperText: 'e.g. hemoglobin, blood_group, allergy, medication',
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: label,
                decoration: const InputDecoration(labelText: 'Label (optional)'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: value,
                decoration: const InputDecoration(labelText: 'Value'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: unit,
                decoration: const InputDecoration(labelText: 'Unit (optional)'),
              ),
            ],
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Add as verified')),
        ],
      ),
    );
    if (ok != true || !context.mounted) return;
    if (await runAction(
      context,
      () => api.post('/review/documents/$id/elements', {
        'attribute': attr.text.trim(),
        if (label.text.trim().isNotEmpty) 'label': label.text.trim(),
        'value': value.text.trim(),
        'unit': unit.text.trim(),
      }),
      success: 'Value added',
    )) {
      reload();
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Review document')),
      body: AsyncView<Map<String, dynamic>>(
        load: () async => asMap(await api.get('/review/documents/$id')),
        builder: (context, doc, reload) {
          final els = asList(doc['elements']);
          final wide = MediaQuery.of(context).size.width >= 1000;
          final preview = Padding(
            padding: const EdgeInsets.all(16),
            child: AuthImage('/files/document/$id', height: wide ? 720 : 340),
          );
          final panel = ListView(
            padding: const EdgeInsets.all(16),
            children: [
              Text('Patient: ${doc['patient_name']}', style: Theme.of(context).textTheme.titleMedium),
              const SizedBox(height: 6),
              Wrap(
                spacing: 8,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  StatusChip('${doc['status']}'),
                  Text(docTypeLabels['${doc['doc_type']}'] ?? '-'),
                  Text('· ${doc['specialty']}'),
                ],
              ),
              const SizedBox(height: 6),
              Row(
                children: [
                  const Expanded(child: Text('Classification confidence')),
                  ConfidenceBar(toDouble(doc['type_confidence'])),
                ],
              ),
              if (doc['correction_requested'] == true)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: InfoBanner('Patient asked for a correction: ${doc['correction_note']}', icon: Icons.edit_note),
                ),
              const SectionTitle('Extracted values'),
              if (els.isEmpty) const Text('The reader found no values. Add them from the document, or reject it.'),
              for (final e in els)
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(8),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        ElementTile(e, dense: true),
                        Padding(
                          padding: const EdgeInsets.only(left: 16),
                          child: Row(
                            children: [
                              ConfidenceBar(toDouble(e['confidence']), width: 90),
                              if (e['audit_sample'] == true)
                                const Padding(
                                  padding: EdgeInsets.only(left: 8),
                                  child: StatusChip('pending', label: 'Audit sample'),
                                ),
                              const Spacer(),
                              if (e['state'] == 'S_PEND') ...[
                                IconButton(
                                  tooltip: 'Confirm',
                                  icon: const Icon(Icons.check_circle, color: Color(0xFF2E7D32)),
                                  onPressed: () => _decide(context, e, 'confirm', reload),
                                ),
                                IconButton(
                                  tooltip: 'Correct',
                                  icon: const Icon(Icons.edit),
                                  onPressed: () => _decide(context, e, 'edit', reload),
                                ),
                                IconButton(
                                  tooltip: 'Reject',
                                  icon: const Icon(Icons.cancel, color: Color(0xFFC62828)),
                                  onPressed: () => _decide(context, e, 'reject', reload),
                                ),
                              ],
                              if (e['state'] == 'S_VER' && e['audit_sample'] == true) ...[
                                TextButton(
                                  onPressed: () => _decide(context, e, 'clear_audit', reload),
                                  child: const Text('Audit OK'),
                                ),
                                TextButton(
                                  onPressed: () => _decide(context, e, 'edit', reload),
                                  child: const Text('Correct'),
                                ),
                              ],
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  OutlinedButton.icon(
                    icon: const Icon(Icons.add),
                    label: const Text('Add missed value'),
                    onPressed: () => _addField(context, reload),
                  ),
                  FilledButton.icon(
                    icon: const Icon(Icons.done_all),
                    label: const Text('Finish review'),
                    onPressed: () async {
                      if (await runAction(
                            context,
                            () => api.post('/review/documents/$id/complete'),
                            success: 'Review finished',
                          ) &&
                          context.mounted) {
                        Navigator.of(context).pop();
                      }
                    },
                  ),
                  TextButton.icon(
                    icon: const Icon(Icons.block, color: Color(0xFFC62828)),
                    label: const Text('Reject document'),
                    onPressed: () async {
                      final r = await askText(
                        context,
                        'Reject document',
                        'Reason shown to the patient',
                        maxLines: 2,
                        ok: 'Reject',
                      );
                      if (r == null || !context.mounted) return;
                      if (await runAction(
                            context,
                            () => api.post('/review/documents/$id/reject', {'reason': r}),
                            success: 'Document rejected',
                          ) &&
                          context.mounted) {
                        Navigator.of(context).pop();
                      }
                    },
                  ),
                ],
              ),
              if ('${doc['raw_text'] ?? ''}'.isNotEmpty)
                ExpansionTile(
                  tilePadding: EdgeInsets.zero,
                  title: const Text('OCR text'),
                  children: [
                    SelectableText('${doc['raw_text']}', style: const TextStyle(fontFamily: 'monospace', fontSize: 12)),
                  ],
                ),
            ],
          );
          if (wide) {
            return Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(child: SingleChildScrollView(child: preview)),
                const VerticalDivider(width: 1),
                Expanded(child: panel),
              ],
            );
          }
          return Column(
            children: [
              preview,
              Expanded(child: panel),
            ],
          );
        },
      ),
    );
  }
}

// ================================================================= conflicts
class ConflictsTab extends StatelessWidget {
  const ConflictsTab({super.key});

  Future<void> _resolve(BuildContext context, Map<String, dynamic> c, VoidCallback reload) async {
    String resolution = 'keep_a';
    final note = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) => AlertDialog(
          title: const Text('Resolve conflict'),
          content: SizedBox(
            width: 460,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('${c['description']}'),
                const SizedBox(height: 12),
                SegmentedButton<String>(
                  segments: [
                    const ButtonSegment(value: 'keep_a', label: Text('Keep A')),
                    const ButtonSegment(value: 'keep_b', label: Text('Keep B')),
                    if (c['rule'] != 'R1') const ButtonSegment(value: 'keep_both', label: Text('Keep both')),
                  ],
                  selected: {resolution},
                  onSelectionChanged: (s) => setLocal(() => resolution = s.first),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: note,
                  maxLines: 3,
                  decoration: const InputDecoration(
                    labelText: 'Resolution note',
                    helperText: 'e.g. New blood grouping test on 1 Dec confirmed A+',
                  ),
                ),
              ],
            ),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Resolve')),
          ],
        ),
      ),
    );
    if (ok != true || !context.mounted) return;
    if (await runAction(
      context,
      () => api.post('/review/conflicts/${c['id']}/resolve', {'resolution': resolution, 'note': note.text.trim()}),
      success: 'Conflict resolved',
    )) {
      reload();
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(listenable: appState, builder: (context, _) => _build(context));
  }

  Widget _build(BuildContext context) {
    if (!appState.physicianApproved) {
      return const EmptyState(icon: Icons.lock_outline, text: 'Available after your certifications are approved.');
    }
    return AsyncView<List<Map<String, dynamic>>>(
      load: () async => asList(await api.get('/review/conflicts')),
      builder: (context, list, reload) {
        if (list.isEmpty) return const EmptyState(icon: Icons.check_circle_outline, text: 'No open conflicts.');
        return PageBody(
          child: ListView(
            padding: const EdgeInsets.all(12),
            children: [
              const InfoBanner(
                'Contact the patient (for example to advise a new laboratory test), then record which value '
                'is accurate. Both values stay in the record with their provenance.',
              ),
              for (final c in list)
                ConflictCard(
                  c,
                  actions: [FilledButton(onPressed: () => _resolve(context, c, reload), child: const Text('Resolve'))],
                ),
            ],
          ),
        );
      },
    );
  }
}

// ================================================================= schedule
class ScheduleTab extends StatefulWidget {
  const ScheduleTab({super.key});

  @override
  State<ScheduleTab> createState() => _ScheduleTabState();
}

class _ScheduleTabState extends State<ScheduleTab> {
  List<Map<String, dynamic>> _hospitals = [];
  int? _hospitalId;
  int? _roomId;
  DateTime _date = DateTime.now().add(const Duration(days: 1));
  TimeOfDay _start = const TimeOfDay(hour: 9, minute: 0);
  TimeOfDay _end = const TimeOfDay(hour: 13, minute: 0);
  int _duration = 30;
  int _version = 0;

  @override
  void initState() {
    super.initState();
    api
        .get('/hospitals')
        .then((h) {
          if (mounted) setState(() => _hospitals = asList(h));
        })
        .catchError((Object _) {});
  }

  String _t(TimeOfDay t) => '${two(t.hour)}:${two(t.minute)}';

  List<Map<String, dynamic>> get _rooms {
    for (final h in _hospitals) {
      if (h['id'] == _hospitalId) return asList(h['rooms']);
    }
    return [];
  }

  Future<void> _create() async {
    if (_roomId == null) {
      showMessage(context, 'Choose a hospital and room', error: true);
      return;
    }
    await runAction(context, () async {
      final r = asMap(
        await api.post('/physicians/me/slots', {
          'room_id': _roomId,
          'date': isoDate(_date),
          'start_time': _t(_start),
          'end_time': _t(_end),
          'duration_minutes': _duration,
        }),
      );
      if (mounted) {
        showMessage(
          context,
          'Created ${r['created']} slots'
          '${(r['skipped_overlapping'] as int) > 0 ? ', skipped ${r['skipped_overlapping']} overlapping' : ''}',
        );
      }
    });
    setState(() => _version++);
  }

  @override
  Widget build(BuildContext context) {
    return PageBody(
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          const SectionTitle('Add working hours'),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Wrap(
                spacing: 12,
                runSpacing: 12,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  SizedBox(
                    width: 260,
                    child: InputDecorator(
                      decoration: const InputDecoration(labelText: 'Hospital', isDense: true),
                      child: DropdownButtonHideUnderline(
                        child: DropdownButton<int>(
                          isExpanded: true,
                          isDense: true,
                          value: _hospitalId,
                          hint: const Text('Choose'),
                          items: [
                            for (final h in _hospitals)
                              DropdownMenuItem<int>(value: h['id'] as int, child: Text('${h['name']} (${h['city']})')),
                          ],
                          onChanged: (v) => setState(() {
                            _hospitalId = v;
                            _roomId = null;
                          }),
                        ),
                      ),
                    ),
                  ),
                  SizedBox(
                    width: 160,
                    child: InputDecorator(
                      decoration: const InputDecoration(labelText: 'Room', isDense: true),
                      child: DropdownButtonHideUnderline(
                        child: DropdownButton<int>(
                          isExpanded: true,
                          isDense: true,
                          value: _roomId,
                          hint: const Text('Choose'),
                          items: [
                            for (final r in _rooms)
                              DropdownMenuItem<int>(value: r['id'] as int, child: Text('${r['name']}')),
                          ],
                          onChanged: (v) => setState(() => _roomId = v),
                        ),
                      ),
                    ),
                  ),
                  ActionChip(
                    avatar: const Icon(Icons.calendar_today, size: 18),
                    label: Text(fmtDate(_date)),
                    onPressed: () async {
                      final now = DateTime.now();
                      final d = await showDatePicker(
                        context: context,
                        initialDate: _date,
                        firstDate: now,
                        lastDate: now.add(const Duration(days: 120)),
                      );
                      if (d != null) setState(() => _date = d);
                    },
                  ),
                  ActionChip(
                    avatar: const Icon(Icons.schedule, size: 18),
                    label: Text('From ${_t(_start)}'),
                    onPressed: () async {
                      final t = await showTimePicker(context: context, initialTime: _start);
                      if (t != null) setState(() => _start = t);
                    },
                  ),
                  ActionChip(
                    avatar: const Icon(Icons.schedule, size: 18),
                    label: Text('To ${_t(_end)}'),
                    onPressed: () async {
                      final t = await showTimePicker(context: context, initialTime: _end);
                      if (t != null) setState(() => _end = t);
                    },
                  ),
                  SegmentedButton<int>(
                    segments: const [
                      ButtonSegment(value: 15, label: Text('15 min')),
                      ButtonSegment(value: 30, label: Text('30 min')),
                      ButtonSegment(value: 60, label: Text('60 min')),
                    ],
                    selected: {_duration},
                    onSelectionChanged: (s) => setState(() => _duration = s.first),
                  ),
                  FilledButton.icon(onPressed: _create, icon: const Icon(Icons.add), label: const Text('Create slots')),
                ],
              ),
            ),
          ),
          const SectionTitle('Upcoming slots (30 days)'),
          AsyncView<List<Map<String, dynamic>>>(
            key: ValueKey(_version),
            load: () async => asList(await api.get('/physicians/me/slots')),
            builder: (context, slots, reload) {
              final upcoming = slots.where((s) => parseDt(s['start'])!.isAfter(DateTime.now())).toList();
              if (upcoming.isEmpty) return const Text('No upcoming slots.');
              final byDay = <String, List<Map<String, dynamic>>>{};
              for (final s in upcoming) {
                byDay.putIfAbsent(isoDate(parseDt(s['start'])!), () => <Map<String, dynamic>>[]).add(s);
              }
              final days = byDay.keys.toList()..sort();
              return Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  for (final d in days) ...[
                    Padding(
                      padding: const EdgeInsets.only(top: 12, bottom: 6),
                      child: Text(fmtDate(DateTime.parse(d)), style: const TextStyle(fontWeight: FontWeight.w600)),
                    ),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        for (final s in byDay[d]!)
                          InputChip(
                            label: Text('${fmtTime(parseDt(s['start'])!)} ${asMap(s['hospital'])['name']}'),
                            backgroundColor: s['state'] == 'held' ? const Color(0xFFE3F2FD) : null,
                            avatar: Icon(s['state'] == 'held' ? Icons.event_busy : Icons.event_available, size: 18),
                            onDeleted: s['state'] == 'held'
                                ? null
                                : () async {
                                    if (await runAction(context, () => api.delete('/physicians/me/slots/${s['id']}'))) {
                                      reload();
                                    }
                                  },
                          ),
                      ],
                    ),
                  ],
                ],
              );
            },
          ),
        ],
      ),
    );
  }
}

// ================================================================= profile + certifications
class PhysicianProfileTab extends StatelessWidget {
  const PhysicianProfileTab({super.key});

  Future<void> _editProfile(BuildContext context, VoidCallback reload) async {
    final p = appState.physician ?? {};
    final bio = TextEditingController(text: '${p['bio'] ?? ''}');
    final years = TextEditingController(text: '${p['years_experience'] ?? 0}');
    final fee = TextEditingController(text: '${p['consultation_fee'] ?? 0}');
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Public profile'),
        content: SizedBox(
          width: 440,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextField(
                controller: bio,
                maxLines: 4,
                decoration: const InputDecoration(labelText: 'About you'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: years,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(labelText: 'Years of experience'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: fee,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(labelText: 'Consultation fee (EGP)'),
              ),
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
    await runAction(context, () async {
      await api.put('/physicians/me/profile', {
        'bio': bio.text.trim(),
        'years_experience': int.tryParse(years.text.trim()) ?? 0,
        'consultation_fee': int.tryParse(fee.text.trim()) ?? 0,
      });
      await appState.refresh();
    }, success: 'Profile saved');
    reload();
  }

  @override
  Widget build(BuildContext context) {
    return AsyncView<List<Map<String, dynamic>>>(
      load: () async => asList(await api.get('/physicians/me/certifications')),
      builder: (context, certs, reload) => _page(context, certs, reload),
    );
  }

  Widget _page(BuildContext context, List<Map<String, dynamic>> certs, VoidCallback reload) {
    final p = appState.physician ?? {};
    return PageBody(
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Card(
            child: ListTile(
              leading: const CircleAvatar(child: Icon(Icons.medical_services)),
              title: Text(appState.name),
              subtitle: Text(
                '${p['specialty']} · ${p['years_experience']} years · fee ${p['consultation_fee']} EGP\n${p['bio'] ?? ''}',
              ),
              isThreeLine: true,
              trailing: OutlinedButton(onPressed: () => _editProfile(context, reload), child: const Text('Edit')),
            ),
          ),
          SectionTitle('Certifications', trailing: StatusChip('${p['cert_status']}')),
          const Text('Upload your medical license and specialty certificates. An administrator verifies them.'),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton.icon(
              icon: const Icon(Icons.upload_file),
              label: const Text('Upload certification'),
              onPressed: () async {
                final title = await askText(
                  context,
                  'Certification',
                  'Title (e.g. Medical license, Board certificate)',
                  ok: 'Choose file',
                );
                if (title == null) return;
                final f = await pickDocument();
                if (f == null || !context.mounted) return;
                if (await runAction(
                  context,
                  () => api.upload('/physicians/me/certifications', f.bytes, f.name, fields: {'title': title}),
                  success: 'Uploaded; waiting for an administrator',
                )) {
                  await appState.refresh();
                  reload();
                }
              },
            ),
          ),
          const SizedBox(height: 8),
          for (final c in certs)
            Card(
              child: ListTile(
                leading: const Icon(Icons.workspace_premium_outlined),
                title: Text('${c['title']}'),
                subtitle: Text(
                  [
                    '${c['filename']} · ${fmtDateTime(c['created_at'])}',
                    if (c['reason'] != null) 'Reason: ${c['reason']}',
                  ].join('\n'),
                ),
                trailing: StatusChip('${c['status']}'),
              ),
            ),
          const SizedBox(height: 16),
          OutlinedButton.icon(
            icon: const Icon(Icons.refresh),
            label: const Text('Refresh approval status'),
            onPressed: () async {
              await appState.refresh();
              reload();
            },
          ),
          const SectionTitle('My reports'),
          const MyReportsCard(),
        ],
      ),
    );
  }
}
