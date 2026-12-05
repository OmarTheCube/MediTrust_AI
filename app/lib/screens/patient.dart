import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../state.dart';
import '../util.dart';
import '../widgets.dart';
import 'chatbot.dart';
import 'family.dart';
import 'messages.dart';
import 'reports.dart';
import 'shared.dart';

class PatientHome extends StatelessWidget {
  const PatientHome({super.key});

  @override
  Widget build(BuildContext context) {
    // Keyed by account: switching to a dependent (fewer tabs) starts from the first tab.
    return AppShell(
      key: ValueKey('${appState.userId}-${appState.acting}'),
      title: appState.acting ? 'For ${appState.name}' : 'Patient',
      banner: patientBanner(),
      pages: patientPages(
        appState.user,
        guardian: !appState.acting && appState.dependents > 0,
        acting: appState.acting,
      ),
    );
  }
}

/// Children and elders have a guardian instead of the chatbot (a safety decision), so they get no Chatbot tab.
bool hasChatbot(Map<String, dynamic>? user) => user?['guardian_email'] == null && accountTypeOf(user) == 'adult';

/// [guardian]: this adult looks after someone (their Family tab lists them). A child's or elder's own account
/// has a Family tab too, showing who looks after them; not while a guardian is acting for it.
List<ShellPage> patientPages(Map<String, dynamic>? user, {bool guardian = false, bool acting = false}) => [
  if (guardian) ShellPage('Family', Icons.family_restroom, (_) => const FamilyTab()),
  if (!acting && accountTypeOf(user) != 'adult')
    ShellPage('Family', Icons.family_restroom, (_) => const MyGuardianTab()),
  ShellPage('Find a doctor', Icons.search, (_) => const SearchTab()),
  ShellPage('Appointments', Icons.event, (_) => const PatientAppointmentsTab()),
  ShellPage('Documents', Icons.description_outlined, (_) => const DocumentsTab()),
  ShellPage('Messages', Icons.forum_outlined, (_) => const ConversationsTab()),
  ShellPage('Health record', Icons.monitor_heart_outlined, (_) => const HealthRecordTab()),
  if (hasChatbot(user)) ShellPage('Chatbot', Icons.chat_bubble_outline, (_) => const ChatbotTab()),
  ShellPage('Privacy', Icons.shield_outlined, (_) => const PrivacyTab()),
];

// ================================================================= search
class SearchTab extends StatefulWidget {
  const SearchTab({super.key});

  @override
  State<SearchTab> createState() => _SearchTabState();
}

class _SearchTabState extends State<SearchTab> {
  final _q = TextEditingController();
  String? _specialty;
  String? _city;
  DateTime? _date;
  String _sort = 'rating';
  List<String> _specialties = [];
  List<String> _cities = [];
  late Future<List<Map<String, dynamic>>> _results;

  @override
  void initState() {
    super.initState();
    _results = _search();
    api
        .get('/meta')
        .then((m) {
          if (!mounted) return;
          final meta = asMap(m);
          setState(() {
            _specialties = List<String>.from(meta['specialties'] as List);
            _cities = List<String>.from(meta['cities'] as List);
          });
        })
        .catchError((Object _) {});
  }

  Future<List<Map<String, dynamic>>> _search() async {
    return asList(
      await api.get('/physicians', {
        'q': _q.text.trim(),
        'specialty': _specialty,
        'city': _city,
        'date': _date == null ? null : isoDate(_date!),
        'sort': _sort,
      }),
    );
  }

  void _run() => setState(() => _results = _search());

  Widget _dropdown(String label, String? value, List<String> items, ValueChanged<String?> onChanged) {
    return SizedBox(
      width: 210,
      child: InputDecorator(
        decoration: InputDecoration(labelText: label, isDense: true),
        child: DropdownButtonHideUnderline(
          child: DropdownButton<String?>(
            isExpanded: true,
            isDense: true,
            value: value,
            items: [
              const DropdownMenuItem<String?>(value: null, child: Text('Any')),
              for (final s in items) DropdownMenuItem<String?>(value: s, child: Text(s)),
            ],
            onChanged: (v) {
              onChanged(v);
              _run();
            },
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return PageBody(
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.all(12),
            child: Wrap(
              spacing: 10,
              runSpacing: 10,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                SizedBox(
                  width: 240,
                  child: TextField(
                    controller: _q,
                    onSubmitted: (_) => _run(),
                    decoration: const InputDecoration(
                      labelText: 'Physician name',
                      isDense: true,
                      prefixIcon: Icon(Icons.search),
                    ),
                  ),
                ),
                _dropdown('Specialty', _specialty, _specialties, (v) => _specialty = v),
                _dropdown('City', _city, _cities, (v) => _city = v),
                InputChip(
                  avatar: const Icon(Icons.calendar_today, size: 18),
                  label: Text(_date == null ? 'Any date' : fmtShortDate(_date!)),
                  onPressed: () async {
                    final now = DateTime.now();
                    final d = await showDatePicker(
                      context: context,
                      initialDate: _date ?? now,
                      firstDate: now,
                      lastDate: now.add(const Duration(days: 90)),
                    );
                    if (d != null) {
                      _date = d;
                      _run();
                    }
                  },
                  onDeleted: _date == null
                      ? null
                      : () {
                          _date = null;
                          _run();
                        },
                ),
                SegmentedButton<String>(
                  segments: const [
                    ButtonSegment(value: 'rating', label: Text('Top rated')),
                    ButtonSegment(value: 'soonest', label: Text('Soonest')),
                    ButtonSegment(value: 'name', label: Text('Name')),
                  ],
                  selected: {_sort},
                  onSelectionChanged: (s) {
                    _sort = s.first;
                    _run();
                  },
                ),
              ],
            ),
          ),
          const Divider(height: 1),
          Expanded(
            child: FutureBuilder<List<Map<String, dynamic>>>(
              future: _results,
              builder: (context, snap) {
                if (snap.connectionState != ConnectionState.done) {
                  return const Center(child: CircularProgressIndicator());
                }
                if (snap.hasError) return ErrorView(message: '${snap.error}', onRetry: _run);
                final list = snap.data!;
                if (list.isEmpty) {
                  return const EmptyState(
                    icon: Icons.person_search,
                    text: 'No approved physicians match these filters.',
                  );
                }
                return ListView.builder(
                  padding: const EdgeInsets.all(12),
                  itemCount: list.length,
                  itemBuilder: (context, i) => _PhysicianCard(list[i]),
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

class _PhysicianCard extends StatelessWidget {
  const _PhysicianCard(this.p);
  final Map<String, dynamic> p;

  @override
  Widget build(BuildContext context) {
    final rating = asMap(p['rating']);
    final next = p['next_free_slot'] == null ? null : asMap(p['next_free_slot']);
    return Card(
      child: ListTile(
        contentPadding: const EdgeInsets.all(12),
        leading: CircleAvatar(child: Text('${p['full_name']}'.replaceAll('Dr. ', '').substring(0, 1))),
        title: Text('${p['full_name']}', style: const TextStyle(fontWeight: FontWeight.w600)),
        subtitle: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('${p['specialty']} · ${p['years_experience']} years · fee ${p['consultation_fee']} EGP'),
            const SizedBox(height: 4),
            Row(
              children: [
                const Icon(Icons.star, size: 16, color: Color(0xFFF9A825)),
                Text(rating['average'] == null ? ' No ratings yet' : ' ${rating['average']} (${rating['count']})'),
                const SizedBox(width: 12),
                const Icon(Icons.place_outlined, size: 16),
                Text(' ${(p['cities'] as List).join(', ')}'),
              ],
            ),
            if (next != null)
              Text('Next free: ${fmtDateTime(next['start'])}', style: const TextStyle(color: Color(0xFF2E7D32))),
          ],
        ),
        trailing: const Icon(Icons.chevron_right),
        onTap: () =>
            Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => PhysicianDetailScreen(p['id'] as int))),
      ),
    );
  }
}

// ================================================================= physician profile and booking
class PhysicianDetailScreen extends StatelessWidget {
  const PhysicianDetailScreen(this.id, {super.key});
  final int id;

  Future<List<dynamic>> _load() => Future.wait<dynamic>([api.get('/physicians/$id'), api.get('/physicians/$id/slots')]);

  Future<void> _book(BuildContext context, Map<String, dynamic> slot, VoidCallback reload) async {
    final start = parseDt(slot['start'])!;
    final hospital = asMap(slot['hospital']);
    final reason = await askText(
      context,
      'Book ${fmtDate(start)} at ${fmtTime(start)}',
      'Reason for visit (optional)',
      required: false,
      maxLines: 3,
      ok: 'Book',
    );
    if (reason == null || !context.mounted) return;
    final ok = await runAction(
      context,
      () => api.post('/appointments', {'slot_id': slot['id'], 'reason': reason}),
      success: 'Appointment requested at ${hospital['name']}. The physician will accept or reject it.',
    );
    if (ok && context.mounted) Navigator.of(context).pop();
    if (!ok) reload();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Physician')),
      body: AsyncView<List<dynamic>>(
        load: _load,
        builder: (context, data, reload) {
          final p = asMap(data[0]);
          final slots = asList(data[1]);
          final rating = asMap(p['rating']);
          final reviews = asList(p['reviews']);
          return PageBody(
            child: ListView(
              padding: const EdgeInsets.all(16),
              children: [
                Text('${p['full_name']}', style: Theme.of(context).textTheme.headlineSmall),
                Text(
                  '${p['specialty']} · ${p['years_experience']} years of experience · fee ${p['consultation_fee']} EGP',
                ),
                const SizedBox(height: 6),
                Row(
                  children: [
                    const Icon(Icons.star, color: Color(0xFFF9A825)),
                    Text(
                      rating['average'] == null
                          ? ' No ratings yet'
                          : ' ${rating['average']} from ${rating['count']} ratings',
                    ),
                  ],
                ),
                if ('${p['bio']}'.isNotEmpty)
                  Padding(padding: const EdgeInsets.only(top: 8), child: Text('${p['bio']}')),
                if (!appState.canAct)
                  const Padding(padding: EdgeInsets.only(top: 12), child: GuardianOnlyNote())
                else if (p['approved'] != false)
                  Padding(
                    padding: const EdgeInsets.only(top: 12),
                    child: Align(
                      alignment: Alignment.centerLeft,
                      child: FilledButton.tonalIcon(
                        icon: const Icon(Icons.forum_outlined),
                        label: const Text('Message'),
                        onPressed: () => openConversation(context, p['id'] as int, '${p['full_name']}'),
                      ),
                    ),
                  ),
                Align(
                  alignment: Alignment.centerLeft,
                  child: ReportButton(
                    personId: p['id'] as int,
                    name: '${p['full_name']}',
                    label: 'Report this physician',
                  ),
                ),
                const SectionTitle('Where'),
                for (final h in asList(p['hospitals']))
                  ListTile(
                    dense: true,
                    leading: const Icon(Icons.local_hospital_outlined),
                    title: Text('${h['name']}'),
                    subtitle: Text('${h['address']}, ${h['city']}'),
                  ),
                const SectionTitle('Choose a time'),
                if (slots.isEmpty)
                  const Text('No free slots in the next two weeks.')
                else if (!appState.canAct)
                  Text('${slots.length} free times. Your guardian can book one for you.')
                else
                  SlotGrid(slots: slots, onPick: (s) => _book(context, s, reload)),
                const SectionTitle('Data access'),
                const Text(
                  'Booking gives this physician temporary access to your records until the appointment '
                  'ends. You can also give access without booking.',
                ),
                const SizedBox(height: 8),
                if (appState.canAct)
                  Align(
                    alignment: Alignment.centerLeft,
                    child: OutlinedButton.icon(
                      icon: const Icon(Icons.verified_user_outlined),
                      label: const Text('Give access to my records'),
                      onPressed: () async {
                        final ok = await confirmDialog(
                          context,
                          'Give access?',
                          '${p['full_name']} will be able to read your verified and pending medical data until you revoke it.',
                          ok: 'Give access',
                        );
                        if (ok && context.mounted) {
                          await runAction(
                            context,
                            () => api.post('/consents', {'physician_id': p['id']}),
                            success: 'Access granted. You can revoke it from Privacy.',
                          );
                        }
                      },
                    ),
                  ),
                SectionTitle('Reviews (${reviews.length})'),
                for (final r in reviews)
                  ListTile(
                    leading: Text(
                      '${r['stars']} ★',
                      style: const TextStyle(color: Color(0xFFF9A825), fontWeight: FontWeight.bold),
                    ),
                    title: Text('${r['comment']}'.isEmpty ? '(no comment)' : '${r['comment']}'),
                    subtitle: Text(fmtDateTime(r['created_at'])),
                  ),
              ],
            ),
          );
        },
      ),
    );
  }
}

/// Free slots grouped by day: pick a day, then a time.
class SlotGrid extends StatefulWidget {
  const SlotGrid({super.key, required this.slots, required this.onPick});
  final List<Map<String, dynamic>> slots;
  final void Function(Map<String, dynamic> slot) onPick;

  @override
  State<SlotGrid> createState() => _SlotGridState();
}

class _SlotGridState extends State<SlotGrid> {
  int _day = 0;

  @override
  Widget build(BuildContext context) {
    final byDay = <String, List<Map<String, dynamic>>>{};
    for (final s in widget.slots) {
      final d = parseDt(s['start'])!;
      byDay.putIfAbsent(isoDate(d), () => <Map<String, dynamic>>[]).add(s);
    }
    final days = byDay.keys.toList()..sort();
    if (days.isEmpty) return const Text('No free slots.');
    final day = _day < days.length ? _day : 0;
    final todays = byDay[days[day]]!;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(
          height: 44,
          child: ListView.separated(
            scrollDirection: Axis.horizontal,
            itemCount: days.length,
            separatorBuilder: (_, _) => const SizedBox(width: 8),
            itemBuilder: (context, i) => ChoiceChip(
              label: Text(fmtShortDate(DateTime.parse(days[i]))),
              selected: i == day,
              onSelected: (_) => setState(() => _day = i),
            ),
          ),
        ),
        const SizedBox(height: 12),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final s in todays)
              ActionChip(
                avatar: const Icon(Icons.schedule, size: 18),
                label: Text('${fmtTime(parseDt(s['start'])!)} · ${asMap(s['hospital'])['name']}'),
                onPressed: () => widget.onPick(s),
              ),
          ],
        ),
      ],
    );
  }
}

// ================================================================= appointments
class PatientAppointmentsTab extends StatefulWidget {
  const PatientAppointmentsTab({super.key});

  @override
  State<PatientAppointmentsTab> createState() => _PatientAppointmentsTabState();
}

class _PatientAppointmentsTabState extends State<PatientAppointmentsTab> {
  String _filter = 'requested,accepted';

  @override
  Widget build(BuildContext context) {
    return PageBody(
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.all(12),
            child: SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'requested,accepted', label: Text('Upcoming')),
                ButtonSegment(value: 'completed', label: Text('Completed')),
                ButtonSegment(value: 'cancelled,rejected', label: Text('Cancelled')),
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
                  return const EmptyState(
                    icon: Icons.event_available,
                    text: 'No appointments here. Find a doctor to book one.',
                  );
                }
                return RefreshIndicator(
                  onRefresh: () async => reload(),
                  child: ListView(
                    padding: const EdgeInsets.all(12),
                    children: [for (final a in list) _PatientAppointmentCard(a, reload)],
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

class _PatientAppointmentCard extends StatelessWidget {
  const _PatientAppointmentCard(this.a, this.reload);
  final Map<String, dynamic> a;
  final VoidCallback reload;

  Future<void> _reschedule(BuildContext context) async {
    final phys = asMap(a['physician']);
    final slots = asList(await api.get('/physicians/${phys['id']}/slots'));
    if (!context.mounted) return;
    final picked = await showDialog<Map<String, dynamic>>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Choose a new time'),
        content: SizedBox(
          width: 520,
          child: slots.isEmpty
              ? const Text('No other free slots.')
              : SingleChildScrollView(
                  child: SlotGrid(slots: slots, onPick: (s) => Navigator.pop(ctx, s)),
                ),
        ),
        actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Close'))],
      ),
    );
    if (picked == null || !context.mounted) return;
    if (await runAction(
      context,
      () => api.post('/appointments/${a['id']}/reschedule', {'slot_id': picked['id']}),
      success: 'Rescheduled; waiting for the physician to accept',
    )) {
      reload();
    }
  }

  Future<void> _rate(BuildContext context) async {
    int stars = 5;
    final comment = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) => AlertDialog(
          title: const Text('Rate your visit'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  for (var i = 1; i <= 5; i++)
                    IconButton(
                      icon: Icon(i <= stars ? Icons.star : Icons.star_border, color: const Color(0xFFF9A825)),
                      onPressed: () => setLocal(() => stars = i),
                    ),
                ],
              ),
              TextField(
                controller: comment,
                maxLines: 3,
                decoration: const InputDecoration(labelText: 'Comment (optional)'),
              ),
            ],
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Submit')),
          ],
        ),
      ),
    );
    if (ok != true || !context.mounted) return;
    if (await runAction(
      context,
      () => api.post('/appointments/${a['id']}/rating', {'stars': stars, 'comment': comment.text.trim()}),
      success: 'Thank you for your rating',
    )) {
      reload();
    }
  }

  @override
  Widget build(BuildContext context) {
    final slot = asMap(a['slot']);
    final h = asMap(slot['hospital']);
    final phys = asMap(a['physician']);
    final status = '${a['status']}';
    final open = status == 'requested' || status == 'accepted';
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
                    '${phys['full_name']} · ${phys['specialty']}',
                    style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 16),
                  ),
                ),
                StatusChip(status),
              ],
            ),
            const SizedBox(height: 6),
            Text('${fmtDateTime(slot['start'])} · ${h['name']}, ${asMap(slot['room'])['name']} (${h['city']})'),
            if ('${a['reason']}'.isNotEmpty)
              Text('Reason: ${a['reason']}', style: const TextStyle(color: Colors.black54)),
            if (a['note'] != null) Text('Note: ${a['note']}', style: const TextStyle(color: Colors.black54)),
            if (a['rating'] != null) Text('Your rating: ${asMap(a['rating'])['stars']} ★'),
            if (a['booked_by_guardian'] == true)
              const Text('Booked by your guardian', style: TextStyle(color: Colors.black54)),
            if (appState.canAct)
              Wrap(
                spacing: 8,
                children: [
                  if (open)
                    TextButton.icon(
                      icon: const Icon(Icons.edit_calendar),
                      label: const Text('Reschedule'),
                      onPressed: () => _reschedule(context),
                    ),
                  if (open)
                    TextButton.icon(
                      icon: const Icon(Icons.cancel_outlined),
                      label: const Text('Cancel'),
                      onPressed: () async {
                        final note = await askText(
                          context,
                          'Cancel appointment',
                          'Reason (optional)',
                          required: false,
                          ok: 'Cancel appointment',
                        );
                        if (note == null || !context.mounted) return;
                        if (await runAction(
                          context,
                          () => api.post('/appointments/${a['id']}/cancel', {'note': note}),
                          success: 'Appointment cancelled',
                        )) {
                          reload();
                        }
                      },
                    ),
                  if (status == 'completed' && a['rating'] == null)
                    FilledButton.tonalIcon(
                      icon: const Icon(Icons.star),
                      label: const Text('Rate'),
                      onPressed: () => _rate(context),
                    ),
                ],
              ),
          ],
        ),
      ),
    );
  }
}

// ================================================================= documents
class DocumentsTab extends StatefulWidget {
  const DocumentsTab({super.key});

  @override
  State<DocumentsTab> createState() => _DocumentsTabState();
}

class _DocumentsTabState extends State<DocumentsTab> {
  List<Map<String, dynamic>>? _docs;
  String? _error;
  bool _uploading = false;
  Timer? _poll;
  Duration _pollDelay = const Duration(seconds: 2);

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final docs = asList(await api.get('/documents'));
      if (!mounted) return;
      setState(() {
        _docs = docs;
        _error = null;
      });
      // OCR / VLM runs in the background: poll while anything is still processing, slowing down
      // from every 2 s to every 15 s (a local vision model can take minutes).
      _poll?.cancel();
      if (docs.any((d) => d['status'] == 'processing')) {
        _poll = Timer(_pollDelay, _load);
        _pollDelay = Duration(seconds: (_pollDelay.inSeconds * 2).clamp(2, 15));
      } else {
        _pollDelay = const Duration(seconds: 2);
      }
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  Future<void> _upload() async {
    final f = await pickDocument();
    if (f == null) return;
    setState(() => _uploading = true);
    if (mounted) {
      await runAction(
        context,
        () => api.upload('/documents', f.bytes, f.name),
        success: 'Uploaded. The document is being read and classified.',
      );
    }
    if (mounted) setState(() => _uploading = false);
    _pollDelay = const Duration(seconds: 2);
    await _load();
  }

  @override
  Widget build(BuildContext context) {
    Widget body;
    if (_error != null) {
      body = ErrorView(message: _error!, onRetry: _load);
    } else if (_docs == null) {
      body = const Center(child: CircularProgressIndicator());
    } else if (_docs!.isEmpty) {
      body = const EmptyState(
        icon: Icons.upload_file,
        text: 'Upload laboratory or clinical results (photo or PDF). Other documents are rejected automatically.',
      );
    } else {
      body = RefreshIndicator(
        onRefresh: _load,
        child: ListView(padding: const EdgeInsets.all(12), children: [for (final d in _docs!) _DocumentCard(d, _load)]),
      );
    }
    return PageBody(
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 12, 12, 0),
            child: Row(
              children: [
                const Expanded(
                  child: Text(
                    'Values with confidence below the threshold, and every blood group, allergy and '
                    'medication dose, are checked by a physician before they become verified.',
                  ),
                ),
                const SizedBox(width: 12),
                if (appState.canAct)
                  FilledButton.icon(
                    onPressed: _uploading ? null : _upload,
                    icon: _uploading
                        ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.upload),
                    label: const Text('Upload'),
                  ),
              ],
            ),
          ),
          Expanded(child: body),
        ],
      ),
    );
  }
}

class _DocumentCard extends StatelessWidget {
  const _DocumentCard(this.d, this.reload);
  final Map<String, dynamic> d;
  final Future<void> Function() reload;

  @override
  Widget build(BuildContext context) {
    final els = asList(d['elements'] ?? <dynamic>[]);
    final pending = els.where((e) => e['state'] == 'S_PEND').length;
    final verified = els.where((e) => e['state'] == 'S_VER').length;
    return Card(
      child: ListTile(
        leading: Icon(d['mime'] == 'application/pdf' ? Icons.picture_as_pdf : Icons.image_outlined),
        title: Text('${d['filename']}'),
        subtitle: Text(
          [
            docTypeLabels['${d['doc_type']}'] ?? 'Reading...',
            if (d['specialty'] != null) '${d['specialty']}',
            if (els.isNotEmpty) '$verified verified, $pending pending',
            fmtDateTime(d['created_at']),
          ].join(' · '),
        ),
        trailing: StatusChip('${d['status']}'),
        onTap: () async {
          await Navigator.of(
            context,
          ).push(MaterialPageRoute<void>(builder: (_) => PatientDocumentScreen(d['id'] as int)));
          reload();
        },
      ),
    );
  }
}

class PatientDocumentScreen extends StatelessWidget {
  const PatientDocumentScreen(this.id, {super.key});
  final int id;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Document')),
      body: AsyncView<Map<String, dynamic>>(
        load: () async => asMap(await api.get('/documents/$id')),
        builder: (context, doc, reload) => PageBody(
          child: DocumentDetail(
            doc,
            footer: (doc['status'] == 'rejected' || doc['status'] == 'processing' || !appState.canAct)
                ? null
                : Padding(
                    padding: const EdgeInsets.only(top: 16),
                    child: Align(
                      alignment: Alignment.centerLeft,
                      child: OutlinedButton.icon(
                        icon: const Icon(Icons.edit_note),
                        label: const Text('Request a correction'),
                        onPressed: () async {
                          final note = await askText(
                            context,
                            'Request a correction',
                            'What is wrong? A physician of the right specialty will re-check it.',
                            maxLines: 3,
                            ok: 'Send',
                          );
                          if (note == null || !context.mounted) return;
                          if (await runAction(
                            context,
                            () => api.post('/documents/$id/correction-request', {'note': note}),
                            success: 'Correction requested',
                          )) {
                            reload();
                          }
                        },
                      ),
                    ),
                  ),
          ),
        ),
      ),
    );
  }
}

// ================================================================= health record
class HealthRecordTab extends StatelessWidget {
  const HealthRecordTab({super.key});

  @override
  Widget build(BuildContext context) {
    return AsyncView<Map<String, dynamic>>(
      load: () async => asMap(await api.get('/patients/me/profile')),
      builder: (context, p, reload) => PageBody(
        child: RefreshIndicator(
          onRefresh: () async => reload(),
          child: ProfileView(
            p,
            header: const InfoBanner(
              'Every value comes from a document you uploaded and shows where it came from. '
              'You cannot type medical values directly; upload a new verified document instead.',
            ),
          ),
        ),
      ),
    );
  }
}

// ================================================================= privacy: consent + access history + account
class PrivacyTab extends StatelessWidget {
  const PrivacyTab({super.key});

  @override
  Widget build(BuildContext context) {
    return AsyncView<List<dynamic>>(
      load: () => Future.wait<dynamic>([api.get('/consents'), api.get('/ledger/me')]),
      builder: (context, data, reload) {
        final consents = asList(data[0]);
        final history = asList(data[1]);
        final active = consents.where((c) => c['status'] == 'active').toList();
        return PageBody(
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              SectionTitle('Who can see my records (${active.length})'),
              if (active.isEmpty) const Text('No physician has access right now.'),
              for (final c in active)
                Card(
                  child: ListTile(
                    leading: const Icon(Icons.verified_user_outlined),
                    title: Text('${asMap(c['physician'])['full_name']} · ${asMap(c['physician'])['specialty']}'),
                    subtitle: Text(
                      c['source'] == 'appointment'
                          ? 'Through appointment #${c['appointment_id']} (ends with the appointment)'
                          : 'Given by you on ${fmtDateTime(c['start'])}',
                    ),
                    trailing: !appState.canAct
                        ? null
                        : TextButton(
                            child: const Text('Revoke'),
                            onPressed: () async {
                              final ok = await confirmDialog(
                                context,
                                'Revoke access?',
                                'The physician loses access immediately.',
                                ok: 'Revoke',
                              );
                              if (ok && context.mounted) {
                                if (await runAction(
                                  context,
                                  () => api.delete('/consents/${c['id']}'),
                                  success: 'Access revoked',
                                )) {
                                  reload();
                                }
                              }
                            },
                          ),
                  ),
                ),
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                title: Text('Past access (${consents.length - active.length})'),
                children: [
                  for (final c in consents.where((c) => c['status'] != 'active'))
                    ListTile(
                      dense: true,
                      title: Text('${asMap(c['physician'])['full_name']}'),
                      subtitle: Text('${fmtDateTime(c['start'])} to ${fmtDateTime(c['end'])}'),
                      trailing: StatusChip('${c['status']}'),
                    ),
                ],
              ),
              const SectionTitle('Access history (consent ledger)'),
              const Text(
                'Every access to your data is recorded in a tamper-evident, hash-chained log.',
                style: TextStyle(color: Colors.black54),
              ),
              const SizedBox(height: 8),
              Card(
                child: Column(
                  children: [
                    for (final h in history.take(60))
                      ListTile(
                        dense: true,
                        leading: const Icon(Icons.history, size: 20),
                        title: Text('${humanize('${h['event_type']}'.toLowerCase())} · by ${h['actor']}'),
                        subtitle: Text('${fmtDateTime(h['created_at'])} · ${'${h['entry_hash']}'.substring(0, 12)}...'),
                      ),
                  ],
                ),
              ),
              if (hasChatbot(appState.user)) ...[const SectionTitle('Chatbot records'), const ChatRecordsCard()],
              const SectionTitle('My reports'),
              const MyReportsCard(),
              const SectionTitle('Account'),
              const AccountCard(),
            ],
          ),
        );
      },
    );
  }
}

/// Update account details (not medical data) after confirming the current password.
class AccountCard extends StatelessWidget {
  const AccountCard({super.key});

  Future<void> _edit(BuildContext context) async {
    final u = appState.user ?? {};
    final name = TextEditingController(text: '${u['full_name']}');
    final phone = TextEditingController(text: '${u['phone'] ?? ''}');
    final email = TextEditingController(text: '${u['email']}');
    final newPw = TextEditingController();
    final current = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Account details'),
        content: SizedBox(
          width: 420,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextField(
                controller: name,
                decoration: const InputDecoration(labelText: 'Full name'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: email,
                decoration: const InputDecoration(labelText: 'Email'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: phone,
                decoration: InputDecoration(labelText: accountTypeOf(u) != 'adult' ? 'Phone (optional)' : 'Phone'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: newPw,
                obscureText: true,
                decoration: const InputDecoration(labelText: 'New password (optional)'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: current,
                obscureText: true,
                // A guardian acting for someone confirms with their own password.
                decoration: InputDecoration(
                  labelText: appState.acting ? 'Your own password (${appState.guardianName})' : 'Current password',
                ),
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
    Map<String, dynamic>? emailChange;
    final saved = await runAction(context, () async {
      final r = await api.patch('/auth/me', {
        'current_password': current.text,
        'full_name': name.text.trim(),
        'email': email.text.trim(),
        if (phone.text.trim().isNotEmpty) 'phone': phone.text.trim(),
        if (newPw.text.isNotEmpty) 'new_password': newPw.text,
      });
      final u = asMap(r);
      // A new password ends every older session; the server sends this session's new token.
      final token = u.remove('token');
      if (token is String) await appState.setToken(token);
      // A new email is not used until the code sent to it is entered.
      final change = u.remove('email_change');
      if (change is Map) emailChange = Map<String, dynamic>.from(change);
      appState.setUser(u);
    }, success: 'Account updated');
    if (saved && emailChange != null && context.mounted) await _confirmEmail(context, emailChange!);
  }

  /// Asks for the code sent to the new address and switches the account to it.
  static Future<void> _confirmEmail(BuildContext context, Map<String, dynamic> change) async {
    final code = await askCode(
      context,
      'Confirm your new email',
      '${change['message']}',
      devCode: change['dev_code'] as String?,
    );
    if (code == null || code.isEmpty || !context.mounted) return;
    await runAction(context, () async {
      appState.setUser(asMap(await api.post('/auth/me/email/confirm', {'code': code.trim()})));
    }, success: 'Email changed to ${change['new_email']}');
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(listenable: appState, builder: (context, _) => _card(context));
  }

  Widget _card(BuildContext context) {
    final u = appState.user ?? {};
    final type = accountTypeOf(u);
    final contact = '${u['email']}${u['phone'] != null ? ' · ${u['phone']}' : ''}';
    return Card(
      child: ListTile(
        leading: const Icon(Icons.person_outline),
        title: Text('${u['full_name']}'),
        subtitle: Text(
          type == 'adult'
              ? '$contact\nNational ID verified · born ${u['birth_date'] ?? '-'}'
              : u['guardian_email'] != null
              ? '$contact\n${humanize(type)} account · verified through ${u['guardian_email']}'
              : '$contact\n${humanize(type)} account · email verified',
        ),
        isThreeLine: true,
        // A child's details are changed by the guardian, acting for them (the server refuses it otherwise).
        trailing: appState.canAct
            ? OutlinedButton(onPressed: () => _edit(context), child: const Text('Edit'))
            : const Tooltip(
                message: 'Your guardian can change these details for you',
                child: Icon(Icons.lock_outline, color: Colors.black38),
              ),
      ),
    );
  }
}
