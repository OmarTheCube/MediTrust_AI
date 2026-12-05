import 'dart:math';

import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../state.dart';
import '../widgets.dart';
import 'patient.dart' show PhysicianDetailScreen;

/// A local model can take a minute or two to answer; the server gives up after two minutes.
const chatTimeout = Duration(seconds: 150);

/// One line of the conversation. [role] is 'user', 'assistant' or 'error' (errors are never sent back).
class ChatLine {
  ChatLine(this.role, this.text, {this.physicians = const [], this.basis, this.emergency = false});
  final String role;
  final String text;
  final List<Map<String, dynamic>> physicians;
  final String? basis;
  final bool emergency;
}

String newConversationId() {
  final r = Random.secure();
  return List.generate(32, (_) => r.nextInt(16).toRadixString(16)).join();
}

/// The conversation lives outside the tab, so switching tabs does not lose it. It is cleared when another
/// user signs in. The server keeps the transcript (for the legal record) and the history the model sees,
/// so the app sends only the new message and the conversation id.
class ChatSession extends ChangeNotifier {
  final List<ChatLine> lines = [];
  bool sending = false;
  int _owner = 0;
  String conversationId = newConversationId();

  void _checkOwner() {
    if (_owner != appState.userId) {
      lines.clear();
      conversationId = newConversationId();
      _owner = appState.userId;
    }
  }

  void clear() {
    lines.clear();
    conversationId = newConversationId();
    notifyListeners();
  }

  /// Deletes this conversation's saved record on the server, then starts a new one.
  Future<void> deleteCurrent() async {
    try {
      await api.delete('/assistant/conversations/$conversationId');
    } on ApiException catch (e) {
      if (e.status != 404) rethrow; // 404: nothing was saved yet
    }
    clear();
  }

  Future<void> send(String text) async {
    _checkOwner();
    final message = text.trim();
    if (message.isEmpty || sending) return;
    lines.removeWhere((l) => l.role == 'error');
    lines.add(ChatLine('user', message));
    sending = true;
    notifyListeners();
    try {
      final r = asMap(
        await api.post('/assistant/chat', {'conversation_id': conversationId, 'message': message}, chatTimeout),
      );
      lines.add(
        ChatLine(
          'assistant',
          '${r['reply']}',
          physicians: asList(r['physicians'] ?? const []),
          basis: r['physicians_basis'] as String?,
          emergency: r['emergency'] == true,
        ),
      );
    } catch (e) {
      lines.add(ChatLine('error', '$e'));
    }
    sending = false;
    notifyListeners();
  }

  /// Send the last question again after an error.
  Future<void> retry() async {
    final lastUser = lines.lastWhere((l) => l.role == 'user', orElse: () => ChatLine('user', ''));
    if (lastUser.text.isEmpty) return;
    lines.remove(lastUser);
    await send(lastUser.text);
  }

  List<ChatLine> get visible {
    _checkOwner();
    return lines;
  }
}

final chatSession = ChatSession();

const _suggestions = [
  'How do I book an appointment?',
  'Find a cardiologist in Cairo',
  'Which specialty handles thyroid concerns?',
  'What does "pending review" mean on my documents?',
];

class ChatbotTab extends StatefulWidget {
  const ChatbotTab({super.key, this.session});
  final ChatSession? session;

  @override
  State<ChatbotTab> createState() => _ChatbotTabState();
}

class _ChatbotTabState extends State<ChatbotTab> {
  final _input = TextEditingController();
  final _scroll = ScrollController();
  ChatSession get _session => widget.session ?? chatSession;

  @override
  void dispose() {
    _input.dispose();
    _scroll.dispose();
    super.dispose();
  }

  Future<void> _send([String? text]) async {
    final message = text ?? _input.text;
    if (message.trim().isEmpty) return;
    _input.clear();
    final done = _session.send(message);
    _scrollToEnd();
    await done;
    _scrollToEnd();
  }

  Future<void> _deleteChat() async {
    final ok = await confirmDialog(
      context,
      'Delete this chat?',
      "This conversation and MediTrust's saved record of it will be deleted. This cannot be undone.",
      ok: 'Delete',
    );
    if (ok && mounted) await runAction(context, _session.deleteCurrent, success: 'Chat deleted');
  }

  void _scrollToEnd() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.animateTo(
          _scroll.position.maxScrollExtent,
          duration: const Duration(milliseconds: 250),
          curve: Curves.easeOut,
        );
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    return PageBody(
      maxWidth: 820,
      child: ListenableBuilder(
        listenable: _session,
        builder: (context, _) {
          final lines = _session.visible;
          return Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(12, 12, 12, 0),
                child: Row(
                  children: [
                    const Expanded(
                      child: InfoBanner(
                        'I help you use MediTrust and find physicians. I cannot diagnose, explain '
                        'results or suggest medicines. In an emergency call 123. MediTrust keeps conversations as '
                        'a record until you delete them.',
                      ),
                    ),
                    if (lines.isNotEmpty) ...[
                      IconButton(
                        tooltip: 'New chat',
                        icon: const Icon(Icons.add_comment_outlined),
                        onPressed: _session.sending ? null : _session.clear,
                      ),
                      IconButton(
                        tooltip: 'Delete this chat',
                        icon: const Icon(Icons.delete_outline),
                        onPressed: _session.sending ? null : _deleteChat,
                      ),
                    ],
                  ],
                ),
              ),
              Expanded(
                child: lines.isEmpty
                    ? _Suggestions(onPick: _send)
                    : ListView.builder(
                        controller: _scroll,
                        padding: const EdgeInsets.all(12),
                        itemCount: lines.length + (_session.sending ? 1 : 0),
                        itemBuilder: (context, i) =>
                            i == lines.length ? const _Typing() : _Bubble(lines[i], onRetry: _session.retry),
                      ),
              ),
              const Divider(height: 1),
              Padding(
                padding: const EdgeInsets.fromLTRB(12, 8, 8, 12),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _input,
                        minLines: 1,
                        maxLines: 4,
                        maxLength: 2000,
                        textInputAction: TextInputAction.send,
                        onSubmitted: (_) => _send(),
                        decoration: const InputDecoration(
                          hintText: 'Ask about the app or finding a physician',
                          counterText: '',
                          isDense: true,
                        ),
                      ),
                    ),
                    const SizedBox(width: 6),
                    IconButton.filled(
                      tooltip: 'Send',
                      icon: const Icon(Icons.send),
                      onPressed: _session.sending ? null : _send,
                    ),
                  ],
                ),
              ),
            ],
          );
        },
      ),
    );
  }
}

class _Suggestions extends StatelessWidget {
  const _Suggestions({required this.onPick});
  final ValueChanged<String> onPick;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.support_agent, size: 48, color: Colors.black38),
            const SizedBox(height: 12),
            const Text('Ask me how to use the app or who to see.', textAlign: TextAlign.center),
            const SizedBox(height: 16),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              alignment: WrapAlignment.center,
              children: [for (final s in _suggestions) ActionChip(label: Text(s), onPressed: () => onPick(s))],
            ),
          ],
        ),
      ),
    );
  }
}

class _Typing extends StatelessWidget {
  const _Typing();

  @override
  Widget build(BuildContext context) {
    return const Padding(
      padding: EdgeInsets.symmetric(vertical: 8),
      child: Row(
        children: [
          SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)),
          SizedBox(width: 10),
          Flexible(
            child: Text('Thinking... this can take up to a minute.', style: TextStyle(color: Colors.black54)),
          ),
        ],
      ),
    );
  }
}

class _Bubble extends StatelessWidget {
  const _Bubble(this.line, {required this.onRetry});
  final ChatLine line;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    if (line.role == 'error') {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: Row(
          children: [
            const Icon(Icons.error_outline, color: Color(0xFFC62828), size: 20),
            const SizedBox(width: 8),
            Expanded(
              child: Text(line.text, style: const TextStyle(color: Color(0xFFC62828))),
            ),
            TextButton(onPressed: onRetry, child: const Text('Try again')),
          ],
        ),
      );
    }
    final mine = line.role == 'user';
    final background = mine
        ? scheme.primaryContainer
        : line.emergency
        ? const Color(0xFFFFEBEE)
        : scheme.surfaceContainerHighest;
    return Align(
      alignment: mine ? Alignment.centerRight : Alignment.centerLeft,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 620),
        child: Container(
          margin: const EdgeInsets.symmetric(vertical: 5),
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: background,
            borderRadius: BorderRadius.circular(14),
            border: line.emergency ? Border.all(color: const Color(0xFFC62828)) : null,
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (line.emergency)
                const Padding(
                  padding: EdgeInsets.only(bottom: 6),
                  child: Row(
                    children: [
                      Icon(Icons.warning_amber_rounded, color: Color(0xFFC62828), size: 20),
                      SizedBox(width: 6),
                      Text(
                        'Emergency? Call 123',
                        style: TextStyle(color: Color(0xFFC62828), fontWeight: FontWeight.w600),
                      ),
                    ],
                  ),
                ),
              SelectableText(line.text),
              if (line.physicians.isNotEmpty) ...[
                const SizedBox(height: 10),
                Text(
                  line.basis != null && line.basis!.startsWith('specialty:')
                      ? 'Physicians in ${line.basis!.substring('specialty:'.length)}'
                      : 'Physicians mentioned',
                  style: Theme.of(context).textTheme.labelMedium,
                ),
                const SizedBox(height: 4),
                Wrap(spacing: 6, runSpacing: 6, children: [for (final p in line.physicians) _PhysicianChip(p)]),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class _PhysicianChip extends StatelessWidget {
  const _PhysicianChip(this.p);
  final Map<String, dynamic> p;

  @override
  Widget build(BuildContext context) {
    final rating = p['rating'] is Map ? asMap(p['rating']) : const <String, dynamic>{};
    final stars = rating['average'] == null ? '' : ' · ${rating['average']} ★';
    return ActionChip(
      avatar: const Icon(Icons.person_outline, size: 18),
      label: Text('${p['full_name']} · ${p['specialty']}$stars'),
      onPressed: () =>
          Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => PhysicianDetailScreen(p['id'] as int))),
    );
  }
}
