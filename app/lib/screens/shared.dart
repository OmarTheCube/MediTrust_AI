import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../util.dart';
import '../widgets.dart';

/// One clinical value with its verification state and provenance (Equation 3.1 / 3.2).
class ElementTile extends StatelessWidget {
  const ElementTile(this.e, {super.key, this.trailing, this.dense = false});
  final Map<String, dynamic> e;
  final Widget? trailing;
  final bool dense;

  @override
  Widget build(BuildContext context) {
    final prov = Map<String, dynamic>.from((e['provenance'] ?? <String, dynamic>{}) as Map);
    final unit = (e['unit'] ?? '') as String;

    // In dense mode the tile has only ~40px for the trailing widget, so show
    // just the status chip (the review screen already shows a ConfidenceBar).
    final Widget defaultTrailing = dense
        ? StatusChip('${e['state']}')
        : Column(
            mainAxisSize: MainAxisSize.min,
            mainAxisAlignment: MainAxisAlignment.center,
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              StatusChip('${e['state']}'),
              const SizedBox(height: 4),
              Text('conf. ${pct(e['confidence'])}', style: const TextStyle(fontSize: 11, color: Colors.black54)),
            ],
          );

    return ListTile(
      dense: dense,
      leading: Icon(
        e['is_critical'] == true ? Icons.priority_high : Icons.science_outlined,
        color: e['is_critical'] == true ? const Color(0xFFC62828) : Colors.black45,
      ),
      title: Text('${e['label']}: ${e['value']}${unit.isEmpty ? '' : ' $unit'}'),
      subtitle: Text(
        '${humanize('${prov['source_type'] ?? ''}')} · document #${e['document_id']} · '
        '${fmtDateTime(prov['timestamp'])}${e['review_note'] != null ? '\nNote: ${e['review_note']}' : ''}',
      ),
      isThreeLine: e['review_note'] != null,
      trailing: trailing ?? defaultTrailing,
    );
  }
}

/// Verified / pending / conflict sections of a patient's evidence-based profile.
class ProfileView extends StatelessWidget {
  const ProfileView(this.profile, {super.key, this.header});
  final Map<String, dynamic> profile;
  final Widget? header;

  @override
  Widget build(BuildContext context) {
    final verified = asList(profile['verified']);
    final pending = asList(profile['pending']);
    final conflicts = asList(profile['conflicts']);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        ?header,
        if (conflicts.isNotEmpty) ...[
          const SectionTitle('Conflicts'),
          const InfoBanner(
            'These values contradict each other. A physician will contact you and may ask for a new laboratory test.',
            icon: Icons.warning_amber,
            color: Color(0xFF8E24AA),
          ),
          for (final c in conflicts) ConflictCard(c),
        ],
        SectionTitle('Verified (${verified.length})'),
        if (verified.isEmpty) const Text('No verified values yet. Upload laboratory or clinical results.'),
        Card(child: Column(children: [for (final e in verified) ElementTile(e)])),
        SectionTitle('Waiting for physician review (${pending.length})'),
        if (pending.isEmpty) const Text('Nothing is waiting for review.'),
        if (pending.isNotEmpty) Card(child: Column(children: [for (final e in pending) ElementTile(e)])),
      ],
    );
  }
}

class ConflictCard extends StatelessWidget {
  const ConflictCard(this.c, {super.key, this.actions});
  final Map<String, dynamic> c;
  final List<Widget>? actions;

  @override
  Widget build(BuildContext context) {
    final a = c['element_a'] == null ? null : asMap(c['element_a']);
    final b = c['element_b'] == null ? null : asMap(c['element_b']);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                StatusChip('conflict', label: 'Rule ${c['rule']}'),
                const SizedBox(width: 8),
                Expanded(
                  child: Text('${c['description']}', style: const TextStyle(fontWeight: FontWeight.w600)),
                ),
                StatusChip('${c['status']}'),
              ],
            ),
            if (c['patient_name'] != null)
              Padding(padding: const EdgeInsets.only(top: 6), child: Text('Patient: ${c['patient_name']}')),
            if (a != null) ElementTile(a, dense: true, trailing: const Text('A')),
            if (b != null) ElementTile(b, dense: true, trailing: const Text('B')),
            if (c['resolution_note'] != null) Text('Resolution: ${c['resolution']} - ${c['resolution_note']}'),
            if (actions != null) Wrap(spacing: 8, children: actions!),
          ],
        ),
      ),
    );
  }
}

/// Document detail: preview, classification, and every extracted field with its confidence.
class DocumentDetail extends StatelessWidget {
  const DocumentDetail(this.doc, {super.key, this.footer});
  final Map<String, dynamic> doc;
  final Widget? footer;

  @override
  Widget build(BuildContext context) {
    final els = asList(doc['elements'] ?? <dynamic>[]);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        AuthImage('/files/document/${doc['id']}', height: 360),
        const SizedBox(height: 12),
        Wrap(
          spacing: 12,
          runSpacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            StatusChip('${doc['status']}'),
            Text(docTypeLabels['${doc['doc_type']}'] ?? 'Not classified yet'),
            if (doc['specialty'] != null) Chip(label: Text('${doc['specialty']}')),
          ],
        ),
        const SizedBox(height: 8),
        Row(
          children: [
            const Expanded(child: Text('Classification confidence')),
            ConfidenceBar(toDouble(doc['type_confidence'])),
          ],
        ),
        const SizedBox(height: 4),
        Row(
          children: [
            const Expanded(child: Text('Average OCR confidence')),
            ConfidenceBar(toDouble(doc['ocr_confidence'])),
          ],
        ),
        const SizedBox(height: 4),
        Text(
          'Reader: ${doc['provider'] ?? '-'} · uploaded ${fmtDateTime(doc['created_at'])}',
          style: const TextStyle(color: Colors.black54, fontSize: 12),
        ),
        if (doc['reject_reason'] != null)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: InfoBanner('${doc['reject_reason']}', icon: Icons.block, color: const Color(0xFFC62828)),
          ),
        if (doc['correction_requested'] == true)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: InfoBanner('Correction requested: ${doc['correction_note'] ?? ''}', icon: Icons.edit_note),
          ),
        SectionTitle('Extracted fields (${els.length})'),
        if (els.isEmpty) const Text('No fields were extracted. A physician will read this document.'),
        for (final e in els)
          Card(
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Column(
                children: [
                  ElementTile(e),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(72, 0, 16, 8),
                    child: Row(
                      children: [
                        const Text('Field confidence  ', style: TextStyle(fontSize: 12)),
                        ConfidenceBar(toDouble(e['confidence'])),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ?footer,
      ],
    );
  }
}
