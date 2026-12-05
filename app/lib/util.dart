import 'package:material_ui/material_ui.dart';

const _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const _days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

DateTime? parseDt(dynamic s) => s == null ? null : DateTime.tryParse(s.toString());

String two(int n) => n.toString().padLeft(2, '0');

String fmtDate(DateTime d) => '${_days[d.weekday - 1]} ${d.day} ${_months[d.month - 1]} ${d.year}';

String fmtShortDate(DateTime d) => '${_days[d.weekday - 1]} ${d.day} ${_months[d.month - 1]}';

String fmtTime(DateTime d) => '${two(d.hour)}:${two(d.minute)}';

String fmtDateTime(dynamic iso) {
  final d = parseDt(iso);
  return d == null ? '-' : '${fmtDate(d)}, ${fmtTime(d)}';
}

String isoDate(DateTime d) => '${d.year}-${two(d.month)}-${two(d.day)}';

String pct(dynamic v) {
  final n = (v is num) ? v.toDouble() : double.tryParse('$v') ?? 0;
  return '${(n * 100).toStringAsFixed(1)}%';
}

double toDouble(dynamic v) => (v is num) ? v.toDouble() : double.tryParse('$v') ?? 0;

String humanize(String s) {
  final t = s.replaceAll('_', ' ');
  return t.isEmpty ? t : t[0].toUpperCase() + t.substring(1);
}

const docTypeLabels = {
  'lab_result': 'Laboratory result',
  'clinical_result': 'Clinical result',
  'other': 'Not a medical result',
};

const stateLabels = {'S_VER': 'Verified', 'S_PEND': 'Pending review', 'S_CONF': 'Conflict', 'REJECTED': 'Rejected'};

Color statusColor(String s) {
  switch (s) {
    case 'S_VER':
    case 'verified':
    case 'approved':
    case 'auto_approved':
    case 'accepted':
    case 'completed':
    case 'active':
      return const Color(0xFF2E7D32);
    case 'S_PEND':
    case 'pending_review':
    case 'pending_admin':
    case 'pending':
    case 'processing':
    case 'requested':
    case 'pending_id':
    case 'pending_contact':
      return const Color(0xFFB26A00);
    case 'S_CONF':
    case 'conflict':
      return const Color(0xFF8E24AA);
    case 'REJECTED':
    case 'rejected':
    case 'cancelled':
    case 'blocked':
    case 'revoked':
      return const Color(0xFFC62828);
    default:
      return const Color(0xFF546E7A);
  }
}

String statusLabel(String s) => stateLabels[s] ?? humanize(s);

/// What the person who looks after a child or an elder is called. A child always has one; an elder may.
const guardianWord = {'child': 'parent or guardian', 'elder': 'caregiver'};

String accountTypeOf(dynamic person) => person is Map ? '${person['account_type'] ?? 'adult'}' : 'adult';

/// " · Child" or " · Elder" after a patient's name; nothing for adults.
String accountTag(dynamic person) => switch (accountTypeOf(person)) {
  'child' => ' · Child',
  'elder' => ' · Elder',
  _ => '',
};
