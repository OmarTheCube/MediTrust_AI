import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../state.dart';
import '../util.dart';
import '../widgets.dart';
import 'family.dart';
import 'reports.dart';

/// Short time for lists and bubbles: the time today, otherwise the date.
String shortWhen(dynamic iso) {
  final d = parseDt(iso);
  if (d == null) return '';
  final now = DateTime.now();
  final today = d.year == now.year && d.month == now.month && d.day == now.day;
  return today ? fmtTime(d) : '${fmtShortDate(d)}, ${fmtTime(d)}';
}

/// Opens (or creates) the patient's conversation with a physician.
Future<void> openConversation(BuildContext context, int physicianId, String name) async {
  try {
    final c = asMap(await api.post('/messages/conversations', {'physician_id': physicianId}));
    if (!context.mounted) return;
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => ThreadScreen(conversationId: c['id'] as int, title: name),
      ),
    );
  } catch (e) {
    if (context.mounted) showMessage(context, '$e', error: true);
  }
}

/// Privacy tab: the saved chatbot conversations, which the patient can delete one by one or all at once.
class ChatRecordsCard extends StatefulWidget {
  const ChatRecordsCard({super.key});

  @override
  State<ChatRecordsCard> createState() => _ChatRecordsCardState();
}

class _ChatRecordsCardState extends State<ChatRecordsCard> {
  late Future<List<Map<String, dynamic>>> _items = _load();

  Future<List<Map<String, dynamic>>> _load() async => asList(await api.get('/assistant/conversations'));

  void _reload() => setState(() => _items = _load());

  Future<void> _delete(String path, String what) async {
    final ok = await confirmDialog(
      context,
      'Delete $what?',
      "MediTrust's saved record will be deleted too. This cannot be undone.",
      ok: 'Delete',
    );
    if (!ok || !mounted) return;
    if (await runAction(context, () => api.delete(path), success: 'Deleted')) _reload();
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<List<Map<String, dynamic>>>(
      future: _items,
      builder: (context, snap) {
        final items = snap.data ?? const <Map<String, dynamic>>[];
        return Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'MediTrust keeps your chatbot conversations as a record until you delete them here. '
                  'Messages with physicians are kept permanently and cannot be deleted.',
                ),
                const SizedBox(height: 8),
                if (snap.connectionState != ConnectionState.done)
                  const LinearProgressIndicator()
                else if (snap.hasError)
                  Text('${snap.error}', style: const TextStyle(color: Color(0xFFC62828)))
                else if (items.isEmpty)
                  const Text('No saved chatbot conversations.', style: TextStyle(color: Colors.black54))
                else ...[
                  for (final c in items)
                    ListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      leading: const Icon(Icons.chat_bubble_outline, size: 20),
                      title: Text(
                        '${c['title']}'.isEmpty ? '(empty)' : '${c['title']}',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      subtitle: Text('${fmtDateTime(c['started_at'])} · ${c['messages']} messages'),
                      trailing: IconButton(
                        tooltip: 'Delete this conversation',
                        icon: const Icon(Icons.delete_outline),
                        onPressed: () => _delete('/assistant/conversations/${c['id']}', 'this chatbot conversation'),
                      ),
                    ),
                  Align(
                    alignment: Alignment.centerRight,
                    child: TextButton.icon(
                      icon: const Icon(Icons.delete_sweep_outlined),
                      label: const Text('Delete all chatbot conversations'),
                      onPressed: () => _delete('/assistant/conversations', 'all ${items.length} chatbot conversations'),
                    ),
                  ),
                ],
              ],
            ),
          ),
        );
      },
    );
  }
}

// ================================================================= conversation list
class ConversationsTab extends StatefulWidget {
  const ConversationsTab({super.key, this.pollEvery = const Duration(seconds: 20)});
  final Duration pollEvery;

  @override
  State<ConversationsTab> createState() => _ConversationsTabState();
}

class _ConversationsTabState extends State<ConversationsTab> {
  List<Map<String, dynamic>>? _items;
  Object? _error;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _load();
    _timer = Timer.periodic(widget.pollEvery, (_) => _load());
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final items = asList(await api.get('/messages/conversations'));
      if (mounted) {
        setState(() {
          _items = items;
          _error = null;
        });
      }
    } catch (e) {
      if (mounted && _items == null) setState(() => _error = e);
    }
  }

  Future<void> _open(Map<String, dynamic> c, String title) async {
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => ThreadScreen(conversationId: c['id'] as int, title: title),
      ),
    );
    _load();
  }

  @override
  Widget build(BuildContext context) {
    final patient = appState.role == 'patient';
    if (_error != null) {
      return ErrorView(
        message: '$_error',
        onRetry: () {
          setState(() => _error = null);
          _load();
        },
      );
    }
    final items = _items;
    if (items == null) return const Center(child: CircularProgressIndicator());
    return PageBody(
      child: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          padding: const EdgeInsets.all(12),
          children: [
            InfoBanner(
              patient
                  ? 'Write to any physician from their profile in Find a doctor, with or without an appointment. '
                        'You can send them documents. MediTrust keeps every message permanently as a record; '
                        'messages cannot be deleted. In an emergency call 123.'
                  : 'Patients can write to you, and you can answer once they have. You cannot send files. '
                        'MediTrust keeps every message permanently as a record; messages cannot be deleted.',
            ),
            if (items.isEmpty)
              EmptyState(
                icon: Icons.forum_outlined,
                text: patient
                    ? 'No messages yet. Open a physician in Find a doctor and press Message.'
                    : 'No patient has written to you yet.',
              ),
            for (final c in items) _tile(c, patient),
          ],
        ),
      ),
    );
  }

  Widget _tile(Map<String, dynamic> c, bool patient) {
    final other = asMap(patient ? c['physician'] : c['patient']);
    final title = '${other['full_name']}';
    final last = c['last_message'] == null ? null : asMap(c['last_message']);
    final unread = (c['unread'] as num?)?.toInt() ?? 0;
    var preview = '';
    if (last != null) {
      final file = last['file'] == null ? null : asMap(last['file']);
      preview =
          '${last['mine'] == true ? 'You: ' : ''}'
          '${file != null ? '📎 ${file['name']}${'${last['text']}'.isEmpty ? '' : ' · '}' : ''}${last['text']}';
    }
    return Card(
      child: ListTile(
        leading: CircleAvatar(child: Icon(patient ? Icons.medical_services_outlined : Icons.person_outline)),
        title: Text(
          patient ? '$title · ${other['specialty']}' : '$title${accountTag(other)}',
          style: TextStyle(fontWeight: unread > 0 ? FontWeight.w700 : FontWeight.normal),
        ),
        subtitle: Text(preview, maxLines: 1, overflow: TextOverflow.ellipsis),
        trailing: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [
            Text(shortWhen(c['last_message_at']), style: Theme.of(context).textTheme.bodySmall),
            if (unread > 0) ...[const SizedBox(height: 4), Badge(label: Text('$unread'))],
          ],
        ),
        onTap: () => _open(c, title),
      ),
    );
  }
}

// ================================================================= one conversation
class ThreadScreen extends StatefulWidget {
  const ThreadScreen({
    super.key,
    required this.conversationId,
    required this.title,
    this.pollEvery = const Duration(seconds: 4),
  });
  final int conversationId;
  final String title;
  final Duration pollEvery;

  @override
  State<ThreadScreen> createState() => _ThreadScreenState();
}

class _ThreadScreenState extends State<ThreadScreen> {
  final _messages = <Map<String, dynamic>>[];
  final _input = TextEditingController();
  final _scroll = ScrollController();
  Map<String, dynamic>? _conv;
  Object? _error;
  bool _loading = true;
  bool _sending = false;
  bool _polling = false;
  Timer? _timer;

  String get _path => '/messages/conversations/${widget.conversationId}';
  int get _lastId => _messages.isEmpty ? 0 : _messages.last['id'] as int;

  @override
  void initState() {
    super.initState();
    _refresh();
    _timer = Timer.periodic(widget.pollEvery, (_) => _refresh());
  }

  @override
  void dispose() {
    _timer?.cancel();
    _input.dispose();
    _scroll.dispose();
    super.dispose();
  }

  /// Adds messages not seen yet, keeping them in order.
  void _add(Iterable<Map<String, dynamic>> items) {
    final seen = {for (final m in _messages) m['id']};
    final fresh = items.where((m) => !seen.contains(m['id'])).toList();
    if (fresh.isEmpty) return;
    _messages
      ..addAll(fresh)
      ..sort((a, b) => (a['id'] as int).compareTo(b['id'] as int));
    _scrollToEnd();
  }

  Future<void> _refresh() async {
    if (_polling) return;
    _polling = true;
    try {
      final r = asMap(await api.get(_path, {'after': '$_lastId'}));
      if (!mounted) return;
      setState(() {
        _conv = asMap(r['conversation']);
        _add(asList(r['messages']));
        _loading = false;
        _error = null;
      });
    } catch (e) {
      if (mounted && _loading) {
        setState(() {
          _error = e;
          _loading = false;
        });
      }
    } finally {
      _polling = false;
    }
  }

  void _scrollToEnd() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.animateTo(
          _scroll.position.maxScrollExtent,
          duration: const Duration(milliseconds: 200),
          curve: Curves.easeOut,
        );
      }
    });
  }

  Future<void> _sendText() async {
    final text = _input.text.trim();
    if (text.isEmpty || _sending) return;
    setState(() => _sending = true);
    try {
      final m = asMap(await api.post('$_path/messages', {'text': text}));
      _input.clear();
      if (mounted) setState(() => _add([m]));
    } catch (e) {
      if (mounted) showMessage(context, '$e', error: true);
    }
    if (mounted) setState(() => _sending = false);
  }

  Future<void> _sendFile() async {
    final picked = await pickDocument();
    if (picked == null || !mounted) return;
    final caption = _input.text.trim();
    final ok = await confirmDialog(
      context,
      'Send this document?',
      '${picked.name} will be sent to ${widget.title}. Only this physician will see it. MediTrust keeps it '
          'permanently as part of this conversation; it cannot be deleted.',
      ok: 'Send',
    );
    if (!ok || !mounted) return;
    setState(() => _sending = true);
    try {
      final m = asMap(await api.upload('$_path/files', picked.bytes, picked.name, fields: {'text': caption}));
      _input.clear();
      if (mounted) setState(() => _add([m]));
    } catch (e) {
      if (mounted) showMessage(context, '$e', error: true);
    }
    if (mounted) setState(() => _sending = false);
  }

  @override
  Widget build(BuildContext context) {
    final conv = _conv;
    final canSend = conv?['can_send'] == true;
    final canAttach = conv?['can_attach'] == true;
    final patient = appState.role == 'patient';
    final other = conv == null ? null : asMap(conv[patient ? 'physician' : 'patient']);
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.title),
        actions: [
          if (other != null && other['id'] != null)
            ReportButton(
              personId: other['id'] as int,
              name: '${other['full_name']}',
              conversationId: conv!['id'] as int?,
            ),
        ],
      ),
      body: _error != null
          ? ErrorView(
              message: '$_error',
              onRetry: () {
                setState(() {
                  _error = null;
                  _loading = true;
                });
                _refresh();
              },
            )
          : _loading
          ? const Center(child: CircularProgressIndicator())
          : PageBody(
              maxWidth: 820,
              child: Column(
                children: [
                  Expanded(
                    child: _messages.isEmpty
                        ? EmptyState(
                            icon: Icons.forum_outlined,
                            text: patient
                                ? 'Write your first message. You can also send a photo or PDF of a document.'
                                : 'No messages.',
                          )
                        : ListView.builder(
                            controller: _scroll,
                            padding: const EdgeInsets.all(12),
                            itemCount: _messages.length,
                            itemBuilder: (context, i) => _MessageBubble(_messages[i]),
                          ),
                  ),
                  const Divider(height: 1),
                  if (patient && !appState.canAct)
                    const Padding(padding: EdgeInsets.all(12), child: GuardianOnlyNote())
                  else if (!canSend)
                    Padding(
                      padding: const EdgeInsets.all(12),
                      child: Text(
                        patient
                            ? 'This physician is not available on MediTrust at the moment, so you cannot send new messages.'
                            : 'You can answer once the patient writes to you.',
                        style: const TextStyle(color: Colors.black54),
                      ),
                    )
                  else
                    Padding(
                      padding: const EdgeInsets.fromLTRB(8, 8, 8, 12),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.end,
                        children: [
                          if (canAttach)
                            IconButton(
                              tooltip: 'Send a document',
                              icon: const Icon(Icons.attach_file),
                              onPressed: _sending ? null : _sendFile,
                            ),
                          Expanded(
                            child: TextField(
                              controller: _input,
                              minLines: 1,
                              maxLines: 5,
                              maxLength: 4000,
                              textInputAction: TextInputAction.send,
                              onSubmitted: (_) => _sendText(),
                              decoration: const InputDecoration(
                                hintText: 'Write a message',
                                counterText: '',
                                isDense: true,
                              ),
                            ),
                          ),
                          const SizedBox(width: 6),
                          IconButton.filled(
                            tooltip: 'Send',
                            icon: _sending
                                ? const SizedBox(
                                    width: 18,
                                    height: 18,
                                    child: CircularProgressIndicator(strokeWidth: 2),
                                  )
                                : const Icon(Icons.send),
                            onPressed: _sending ? null : _sendText,
                          ),
                        ],
                      ),
                    ),
                ],
              ),
            ),
    );
  }
}

class _MessageBubble extends StatelessWidget {
  const _MessageBubble(this.m);
  final Map<String, dynamic> m;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final mine = m['mine'] == true;
    final file = m['file'] == null ? null : asMap(m['file']);
    final text = '${m['text'] ?? ''}';
    return Align(
      alignment: mine ? Alignment.centerRight : Alignment.centerLeft,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 560),
        child: Container(
          margin: const EdgeInsets.symmetric(vertical: 4),
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 6),
          decoration: BoxDecoration(
            color: mine ? scheme.primaryContainer : scheme.surfaceContainerHighest,
            borderRadius: BorderRadius.circular(14),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (file != null)
                ActionChip(
                  avatar: Icon(
                    file['mime'] == 'application/pdf' ? Icons.picture_as_pdf_outlined : Icons.image_outlined,
                  ),
                  label: Text('${file['name']}'),
                  onPressed: () => showDialog<void>(
                    context: context,
                    builder: (ctx) => AlertDialog(
                      title: Text('${file['name']}'),
                      content: SizedBox(width: 640, child: AuthImage('/messages/files/${m['id']}', height: 520)),
                      actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Close'))],
                    ),
                  ),
                ),
              if (text.isNotEmpty) SelectableText(text),
              const SizedBox(height: 2),
              Text(
                m['by_guardian'] == true
                    ? 'Written by the guardian · ${shortWhen(m['created_at'])}'
                    : shortWhen(m['created_at']),
                style: Theme.of(context).textTheme.labelSmall?.copyWith(color: Colors.black45),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
