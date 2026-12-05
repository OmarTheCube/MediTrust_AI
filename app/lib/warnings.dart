import 'dart:async';

import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'state.dart';
import 'util.dart';

/// Warnings from an administrator, delivered with the observer pattern.
///
/// [WarningCenter] is the subject: it holds the warnings the signed-in account has not acknowledged and
/// notifies its listeners whenever that list changes. [WarningToastHost] is the observer that shows them
/// as a toast over every screen. Other widgets can listen too (`warningCenter.addListener`).
class WarningCenter extends ChangeNotifier {
  final List<Map<String, dynamic>> _pending = [];

  List<Map<String, dynamic>> get pending => List.unmodifiable(_pending);

  /// The warning the toast shows now (the oldest one not acknowledged).
  Map<String, dynamic>? get current => _pending.isEmpty ? null : _pending.first;

  /// Replaces the pending list, notifying observers only if it really changed.
  void update(Iterable<Map<String, dynamic>> warnings) {
    final fresh = warnings.where((w) => w['acknowledged_at'] == null).toList()
      ..sort((a, b) => (a['id'] as int).compareTo(b['id'] as int));
    if (_ids(fresh) == _ids(_pending)) return;
    _pending
      ..clear()
      ..addAll(fresh);
    notifyListeners();
  }

  /// Asks the server for new warnings (an administrator may have just validated a report).
  Future<void> check() async {
    if (!appState.loggedIn || appState.role == 'admin' || appState.status != 'active') {
      update(const []);
      return;
    }
    try {
      update(asList(await api.get('/warnings')));
    } catch (_) {
      // Offline or signed out meanwhile: try again at the next check.
    }
  }

  Future<void> acknowledge(int id) async {
    await api.post('/warnings/$id/acknowledge');
    _pending.removeWhere((w) => w['id'] == id);
    notifyListeners();
  }

  static String _ids(List<Map<String, dynamic>> ws) => ws.map((w) => w['id']).join(',');
}

final warningCenter = WarningCenter();

/// Observes [warningCenter] (and the session) and shows the current warning as a toast in the corner of the
/// screen. The toast stays until the user presses "I understand". It checks for new warnings every
/// [checkEvery] while someone is signed in.
class WarningToastHost extends StatefulWidget {
  const WarningToastHost({super.key, required this.child, this.checkEvery = const Duration(seconds: 30)});
  final Widget child;
  final Duration? checkEvery;

  @override
  State<WarningToastHost> createState() => _WarningToastHostState();
}

class _WarningToastHostState extends State<WarningToastHost> {
  Timer? _timer;
  String? _session;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    warningCenter.addListener(_changed);
    appState.addListener(_sessionChanged);
    _sessionChanged();
    if (widget.checkEvery != null) _timer = Timer.periodic(widget.checkEvery!, (_) => warningCenter.check());
  }

  @override
  void dispose() {
    _timer?.cancel();
    warningCenter.removeListener(_changed);
    appState.removeListener(_sessionChanged);
    super.dispose();
  }

  void _changed() {
    if (mounted) setState(() {});
  }

  /// A new sign-in (or a guardian switching accounts) brings that account's warnings with it.
  void _sessionChanged() {
    final session = appState.loggedIn ? '${appState.userId}:${api.token}' : null;
    if (session == _session) return;
    _session = session;
    warningCenter.update(session == null ? const [] : appState.warnings);
  }

  Future<void> _acknowledge(int id) async {
    setState(() => _busy = true);
    try {
      await warningCenter.acknowledge(id);
    } catch (_) {
      // Keep the toast; the user can press again.
    }
    if (mounted) setState(() => _busy = false);
  }

  @override
  Widget build(BuildContext context) {
    final w = warningCenter.current;
    final count = warningCenter.pending.length;
    return Stack(
      children: [
        widget.child,
        Positioned(
          right: 16,
          bottom: 16,
          left: MediaQuery.of(context).size.width < 520 ? 16 : null,
          child: AnimatedSwitcher(
            duration: const Duration(milliseconds: 250),
            transitionBuilder: (child, anim) => SlideTransition(
              position: Tween(begin: const Offset(0, 0.4), end: Offset.zero).animate(anim),
              child: FadeTransition(opacity: anim, child: child),
            ),
            child: w == null
                ? const SizedBox.shrink()
                : _WarningToast(
                    key: ValueKey(w['id']),
                    warning: w,
                    position: count > 1 ? '1 of $count' : null,
                    busy: _busy,
                    onAcknowledge: () => _acknowledge(w['id'] as int),
                  ),
          ),
        ),
      ],
    );
  }
}

class _WarningToast extends StatelessWidget {
  const _WarningToast({
    super.key,
    required this.warning,
    required this.onAcknowledge,
    this.position,
    this.busy = false,
  });
  final Map<String, dynamic> warning;
  final VoidCallback onAcknowledge;
  final String? position;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    const red = Color(0xFFC62828);
    return ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 420),
      child: Material(
        elevation: 8,
        borderRadius: BorderRadius.circular(12),
        color: Colors.white,
        child: Container(
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(12),
            border: const Border(left: BorderSide(color: red, width: 5)),
          ),
          padding: const EdgeInsets.fromLTRB(14, 12, 12, 8),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Icon(Icons.warning_amber_rounded, color: red),
                  const SizedBox(width: 8),
                  const Expanded(
                    child: Text(
                      'Warning from MediTrust',
                      style: TextStyle(fontWeight: FontWeight.w700, color: red),
                    ),
                  ),
                  if (position != null) Text(position!, style: const TextStyle(color: Colors.black54, fontSize: 12)),
                ],
              ),
              const SizedBox(height: 6),
              Text('${warning['message']}'),
              const SizedBox(height: 4),
              Text(
                'An administrator reviewed a report about ${appState.acting ? "${appState.name}'s" : 'your'} account. '
                'Accounts that keep breaking the rules can be blocked. · ${fmtDateTime(warning['created_at'])}',
                style: const TextStyle(color: Colors.black54, fontSize: 12),
              ),
              Align(
                alignment: Alignment.centerRight,
                child: TextButton(onPressed: busy ? null : onAcknowledge, child: const Text('I understand')),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
