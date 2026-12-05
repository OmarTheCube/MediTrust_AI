import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'state.dart';
import 'util.dart';

// ---------------------------------------------------------------- async loading
/// Loads data with [load] and rebuilds with [builder]; the builder gets a reload callback.
class AsyncView<T> extends StatefulWidget {
  const AsyncView({super.key, required this.load, required this.builder});
  final Future<T> Function() load;
  final Widget Function(BuildContext context, T data, VoidCallback reload) builder;

  @override
  State<AsyncView<T>> createState() => _AsyncViewState<T>();
}

class _AsyncViewState<T> extends State<AsyncView<T>> {
  late Future<T> _future;

  @override
  void initState() {
    super.initState();
    _future = widget.load();
  }

  void _reload() {
    if (!mounted) return;
    setState(() {
      _future = widget.load();
    });
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<T>(
      future: _future,
      builder: (context, snap) {
        if (snap.connectionState != ConnectionState.done) {
          return const Center(
            child: Padding(padding: EdgeInsets.all(32), child: CircularProgressIndicator()),
          );
        }
        if (snap.hasError) {
          return ErrorView(message: '${snap.error}', onRetry: _reload);
        }
        return widget.builder(context, snap.data as T, _reload);
      },
    );
  }
}

class ErrorView extends StatelessWidget {
  const ErrorView({super.key, required this.message, this.onRetry});
  final String message;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.error_outline, size: 40, color: Color(0xFFC62828)),
            const SizedBox(height: 12),
            Text(message, textAlign: TextAlign.center),
            if (onRetry != null) ...[
              const SizedBox(height: 12),
              OutlinedButton.icon(onPressed: onRetry, icon: const Icon(Icons.refresh), label: const Text('Try again')),
            ],
          ],
        ),
      ),
    );
  }
}

class EmptyState extends StatelessWidget {
  const EmptyState({super.key, required this.icon, required this.text, this.action});
  final IconData icon;
  final String text;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 48, color: Colors.black38),
            const SizedBox(height: 12),
            Text(
              text,
              textAlign: TextAlign.center,
              style: const TextStyle(color: Colors.black54),
            ),
            if (action != null) ...[const SizedBox(height: 16), action!],
          ],
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------- small pieces
class StatusChip extends StatelessWidget {
  const StatusChip(this.status, {super.key, this.label});
  final String status;
  final String? label;

  @override
  Widget build(BuildContext context) {
    final c = statusColor(status);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: c.withAlpha(28),
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: c),
      ),
      child: Text(
        label ?? statusLabel(status),
        style: TextStyle(color: c, fontSize: 12, fontWeight: FontWeight.w600),
      ),
    );
  }
}

class ConfidenceBar extends StatelessWidget {
  const ConfidenceBar(this.value, {super.key, this.width = 120});
  final double value;
  final double width;

  @override
  Widget build(BuildContext context) {
    final color = value >= 0.99
        ? const Color(0xFF2E7D32)
        : value >= 0.90
        ? const Color(0xFFB26A00)
        : const Color(0xFFC62828);
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        SizedBox(
          width: width,
          child: ClipRRect(
            borderRadius: BorderRadius.circular(4),
            child: LinearProgressIndicator(
              value: value.clamp(0.0, 1.0),
              minHeight: 8,
              color: color,
              backgroundColor: const Color(0xFFE0E0E0),
            ),
          ),
        ),
        const SizedBox(width: 8),
        Text(
          pct(value),
          style: TextStyle(color: color, fontWeight: FontWeight.w600, fontSize: 12),
        ),
      ],
    );
  }
}

class InfoBanner extends StatelessWidget {
  const InfoBanner(this.text, {super.key, this.icon = Icons.info_outline, this.color = const Color(0xFF1565C0)});
  final String text;
  final IconData icon;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: color.withAlpha(20),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: color.withAlpha(90)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, color: color, size: 20),
          const SizedBox(width: 10),
          Expanded(child: Text(text)),
        ],
      ),
    );
  }
}

class SectionTitle extends StatelessWidget {
  const SectionTitle(this.text, {super.key, this.trailing});
  final String text;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 16, bottom: 8),
      child: Row(
        children: [
          Expanded(child: Text(text, style: Theme.of(context).textTheme.titleMedium)),
          ?trailing,
        ],
      ),
    );
  }
}

/// Centers content and limits its width on large web screens.
class PageBody extends StatelessWidget {
  const PageBody({super.key, required this.child, this.maxWidth = 980});
  final Widget child;
  final double maxWidth;

  @override
  Widget build(BuildContext context) {
    return Align(
      alignment: Alignment.topCenter,
      child: ConstrainedBox(
        constraints: BoxConstraints(maxWidth: maxWidth),
        child: child,
      ),
    );
  }
}

// ---------------------------------------------------------------- feedback and dialogs
void showMessage(BuildContext context, String text, {bool error = false}) {
  ScaffoldMessenger.of(context).showSnackBar(
    SnackBar(
      content: Text(text),
      backgroundColor: error ? const Color(0xFFC62828) : null,
      behavior: SnackBarBehavior.floating,
    ),
  );
}

/// Runs an API action, shows a snackbar for success or failure, returns true on success.
Future<bool> runAction(BuildContext context, Future<dynamic> Function() action, {String? success}) async {
  try {
    await action();
    if (context.mounted && success != null) showMessage(context, success);
    return true;
  } catch (e) {
    if (context.mounted) showMessage(context, '$e', error: true);
    return false;
  }
}

Future<bool> confirmDialog(BuildContext context, String title, String message, {String ok = 'Confirm'}) async {
  final r = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(title),
      content: Text(message),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.pop(ctx, true), child: Text(ok)),
      ],
    ),
  );
  return r ?? false;
}

/// Asks for one line of text. Returns null when cancelled.
Future<String?> askText(
  BuildContext context,
  String title,
  String label, {
  String initial = '',
  bool required = true,
  int maxLines = 1,
  String ok = 'Save',
}) async {
  final ctrl = TextEditingController(text: initial);
  final r = await showDialog<String>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(title),
      content: SizedBox(
        width: 420,
        child: TextField(
          controller: ctrl,
          autofocus: true,
          maxLines: maxLines,
          decoration: InputDecoration(labelText: label, border: const OutlineInputBorder()),
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
        FilledButton(
          onPressed: () {
            if (required && ctrl.text.trim().isEmpty) return;
            Navigator.pop(ctx, ctrl.text.trim());
          },
          child: Text(ok),
        ),
      ],
    ),
  );
  return r;
}

/// Asks for a 6-digit code that was emailed to someone. [devCode] is shown in development mode (no email
/// server). Returns null when cancelled.
Future<String?> askCode(BuildContext context, String title, String message, {String? devCode}) async {
  final ctrl = TextEditingController();
  ScaffoldMessenger.of(context).hideCurrentSnackBar();
  final r = await showDialog<String>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(title),
      content: SizedBox(
        width: 420,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(message),
            if (devCode != null)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text('Development code: $devCode', style: const TextStyle(color: Colors.black54)),
              ),
            const SizedBox(height: 12),
            TextField(
              key: const Key('code'),
              controller: ctrl,
              autofocus: true,
              keyboardType: TextInputType.number,
              maxLength: 6,
              decoration: const InputDecoration(labelText: 'Code', border: OutlineInputBorder()),
            ),
          ],
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.pop(ctx, ctrl.text.trim()), child: const Text('Confirm')),
      ],
    ),
  );
  return r?.trim();
}

// ---------------------------------------------------------------- files
class PickedFile {
  PickedFile(this.name, this.bytes);
  final String name;
  final Uint8List bytes;
}

Future<PickedFile?> pickDocument() async {
  final files = await FilePicker.pickFiles(
    type: FileType.custom,
    allowedExtensions: const ['jpg', 'jpeg', 'png', 'webp', 'pdf'],
  );
  if (files.isEmpty) return null;
  final f = files.first;
  final data = await f.readAsBytes();
  return PickedFile(f.name, data);
}

/// Shows an authenticated image preview (the backend renders PDFs to PNG). Tap to zoom.
/// A Proxy for Image: it stands in for the picture, fetches the bytes with the session's token only when
/// shown (a plain network image cannot send it), and shows a placeholder until they arrive.
class AuthImage extends StatefulWidget {
  const AuthImage(this.path, {super.key, this.height = 320});
  final String path;
  final double height;

  @override
  State<AuthImage> createState() => _AuthImageState();
}

class _AuthImageState extends State<AuthImage> {
  late Future<Uint8List> _bytes;

  @override
  void initState() {
    super.initState();
    _bytes = api.bytes(widget.path);
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<Uint8List>(
      future: _bytes,
      builder: (context, snap) {
        if (snap.connectionState != ConnectionState.done) {
          return SizedBox(
            height: widget.height,
            child: const Center(child: CircularProgressIndicator()),
          );
        }
        if (snap.hasError || snap.data == null) {
          return SizedBox(height: 80, child: Center(child: Text('${snap.error ?? 'No preview'}')));
        }
        final data = snap.data!;
        return InkWell(
          onTap: () => showDialog<void>(
            context: context,
            builder: (ctx) => Dialog(
              insetPadding: const EdgeInsets.all(16),
              child: Stack(
                children: [
                  InteractiveViewer(maxScale: 6, child: Image.memory(data)),
                  Positioned(
                    right: 4,
                    top: 4,
                    child: IconButton.filledTonal(onPressed: () => Navigator.pop(ctx), icon: const Icon(Icons.close)),
                  ),
                ],
              ),
            ),
          ),
          child: Container(
            height: widget.height,
            decoration: BoxDecoration(
              border: Border.all(color: Colors.black12),
              borderRadius: BorderRadius.circular(8),
            ),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(8),
              child: Image.memory(data, fit: BoxFit.contain),
            ),
          ),
        );
      },
    );
  }
}

// ---------------------------------------------------------------- responsive shell
class ShellPage {
  const ShellPage(this.label, this.icon, this.builder);
  final String label;
  final IconData icon;
  final WidgetBuilder builder;
}

/// Navigation rail on wide screens (web, tablets), bottom bar on phones.
class AppShell extends StatefulWidget {
  const AppShell({super.key, required this.title, required this.pages, this.banner});
  final String title;
  final List<ShellPage> pages;
  final Widget? banner;

  @override
  State<AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<AppShell> {
  int index = 0;

  @override
  Widget build(BuildContext context) {
    final wide = MediaQuery.of(context).size.width >= 840;
    // The page list can shrink while this shell is kept (for example after a refresh of the account).
    if (index >= widget.pages.length) index = 0;
    final page = widget.pages[index];
    final body = Column(
      children: [
        if (widget.banner != null) Padding(padding: const EdgeInsets.fromLTRB(12, 12, 12, 0), child: widget.banner!),
        Expanded(
          child: KeyedSubtree(key: ValueKey(index), child: page.builder(context)),
        ),
      ],
    );
    return Scaffold(
      appBar: AppBar(
        title: Text(wide ? '${widget.title} - ${page.label}' : page.label),
        actions: [
          Padding(
            padding: const EdgeInsets.only(right: 4),
            child: Center(child: Text(appState.name, style: const TextStyle(fontSize: 13))),
          ),
          IconButton(tooltip: 'Log out', icon: const Icon(Icons.logout), onPressed: () => appState.logout()),
        ],
      ),
      body: wide
          ? Row(
              children: [
                NavigationRail(
                  selectedIndex: index,
                  labelType: NavigationRailLabelType.all,
                  onDestinationSelected: (i) => setState(() => index = i),
                  destinations: [
                    for (final p in widget.pages) NavigationRailDestination(icon: Icon(p.icon), label: Text(p.label)),
                  ],
                ),
                const VerticalDivider(width: 1),
                Expanded(child: body),
              ],
            )
          : body,
      bottomNavigationBar: wide ? null : _bottomBar(),
    );
  }

  /// Phones fit about five tabs; the rest go under "More" (which shows the open one when it is there).
  static const _barSlots = 5;

  Widget _bottomBar() {
    final pages = widget.pages;
    final overflow = pages.length > _barSlots;
    final shown = overflow ? _barSlots - 1 : pages.length;
    final inMore = overflow && index >= shown;
    return NavigationBar(
      selectedIndex: inMore ? shown : index,
      onDestinationSelected: (i) => overflow && i == shown ? _openMore(shown) : setState(() => index = i),
      destinations: [
        for (final p in pages.take(shown)) NavigationDestination(icon: Icon(p.icon), label: p.label),
        if (overflow)
          NavigationDestination(
            icon: Icon(inMore ? pages[index].icon : Icons.more_horiz),
            label: inMore ? pages[index].label : 'More',
          ),
      ],
    );
  }

  Future<void> _openMore(int from) async {
    final picked = await showModalBottomSheet<int>(
      context: context,
      builder: (ctx) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            for (var i = from; i < widget.pages.length; i++)
              ListTile(
                leading: Icon(widget.pages[i].icon),
                title: Text(widget.pages[i].label),
                selected: i == index,
                onTap: () => Navigator.pop(ctx, i),
              ),
          ],
        ),
      ),
    );
    if (picked != null && mounted) setState(() => index = picked);
  }
}
