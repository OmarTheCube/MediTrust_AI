import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../state.dart';
import '../util.dart';
import '../widgets.dart';

/// Shown where a child's account would book, message or upload: only the guardian can, for them.
class GuardianOnlyNote extends StatelessWidget {
  const GuardianOnlyNote({super.key});

  @override
  Widget build(BuildContext context) {
    final guardian = appState.user?['guardian_email'];
    return Text(
      'Your guardian${guardian != null ? ' ($guardian)' : ''} books appointments, messages physicians and '
      'uploads documents for you, from their own MediTrust account.',
      style: const TextStyle(color: Colors.black54),
    );
  }
}

/// Banner at the top of the patient app: who is acting, or what a child's account cannot do alone.
Widget? patientBanner() {
  final u = appState.user ?? const <String, dynamic>{};
  if (appState.acting) {
    return _ActingBanner(name: '${u['full_name']}', kind: humanize(accountTypeOf(u)));
  }
  if (!appState.canAct) {
    return const InfoBanner(
      'Your guardian books appointments, messages physicians and uploads documents for you, from their own '
      'MediTrust account. You can see everything here.',
      icon: Icons.family_restroom,
      color: Color(0xFF6A1B9A),
    );
  }
  return null;
}

class _ActingBanner extends StatelessWidget {
  const _ActingBanner({required this.name, required this.kind});
  final String name;
  final String kind;

  @override
  Widget build(BuildContext context) {
    const color = Color(0xFF6A1B9A);
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.fromLTRB(12, 8, 8, 8),
      decoration: BoxDecoration(
        color: color.withAlpha(20),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: color.withAlpha(90)),
      ),
      child: Row(
        children: [
          const Icon(Icons.family_restroom, color: color),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              'You are acting for $name ($kind). What you do here is recorded as done by you, '
              '${appState.guardianName}, on their behalf.',
            ),
          ),
          const SizedBox(width: 8),
          FilledButton.tonal(onPressed: () => appState.stopActing(), child: const Text('Back to my account')),
        ],
      ),
    );
  }
}

/// The guardian's list of the children and elders who named their email.
class FamilyTab extends StatelessWidget {
  const FamilyTab({super.key});

  @override
  Widget build(BuildContext context) {
    return AsyncView<List<Map<String, dynamic>>>(
      load: () async => asList(await api.get('/guardian/dependents')),
      builder: (context, people, reload) => PageBody(
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            const InfoBanner(
              'These people named you as their guardian. Press "Act for" to use MediTrust for them: book '
              'appointments, message physicians, upload documents. A child can only do these through you; an '
              'elder can also do them alone. Everything you do is recorded as done by you on their behalf.',
              icon: Icons.family_restroom,
            ),
            if (people.isEmpty)
              const EmptyState(icon: Icons.family_restroom, text: 'Nobody has named you as their guardian yet.'),
            for (final d in people) _DependentCard(d),
          ],
        ),
      ),
    );
  }
}

/// A child's or elder's own Family tab: who looks after them. An elder can name a caregiver (the caregiver
/// gets a code by email and passes it on, as at sign-up), change them or remove them. A child only sees theirs.
class MyGuardianTab extends StatelessWidget {
  const MyGuardianTab({super.key});

  @override
  Widget build(BuildContext context) {
    return AsyncView<Map<String, dynamic>>(
      load: () async => asMap(await api.get('/guardian/mine')),
      builder: (context, g, reload) {
        final child = g['account_type'] == 'child';
        final email = g['guardian_email'] as String?;
        final canChange = g['can_change'] == true;
        final word = child ? 'guardian' : 'caregiver';
        return PageBody(
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              InfoBanner(
                child
                    ? 'Your guardian books appointments, messages physicians, uploads documents and changes your '
                          'account details for you, from their own MediTrust account.'
                    : 'A caregiver or family member can use MediTrust for you from their own account: book '
                          'appointments, message physicians, upload documents. You can still do everything yourself.',
                icon: Icons.family_restroom,
              ),
              if (email == null)
                EmptyState(
                  icon: Icons.family_restroom,
                  text:
                      'You have no caregiver. You can add one at any time: we email them a code, and they give '
                      'it to you if they agree.',
                  action: canChange
                      ? FilledButton.icon(
                          onPressed: () => _addCaregiver(context, reload),
                          icon: const Icon(Icons.person_add_alt),
                          label: const Text('Add a caregiver'),
                        )
                      : null,
                )
              else
                Card(
                  child: ListTile(
                    leading: const Icon(Icons.shield_outlined, size: 32),
                    title: Text(g['guardian_name'] != null ? '${g['guardian_name']}' : email),
                    subtitle: Text(
                      g['linked'] == true
                          ? '$email\nYour $word. They can act for you from their Family tab.'
                          : '$email\nYour $word. They can act for you once they sign in to MediTrust with this email.',
                    ),
                    isThreeLine: true,
                  ),
                ),
              if (email != null && canChange)
                Wrap(
                  spacing: 8,
                  children: [
                    OutlinedButton.icon(
                      onPressed: () => _addCaregiver(context, reload),
                      icon: const Icon(Icons.swap_horiz),
                      label: const Text('Change caregiver'),
                    ),
                    TextButton.icon(
                      onPressed: () => _remove(context, reload, email),
                      icon: const Icon(Icons.person_remove_outlined),
                      label: const Text('Remove caregiver'),
                    ),
                  ],
                ),
            ],
          ),
        );
      },
    );
  }

  static Future<void> _addCaregiver(BuildContext context, VoidCallback reload) async {
    final email = await askText(context, 'Add a caregiver', "Caregiver's or family member's email", ok: 'Send code');
    if (email == null || email.isEmpty || !context.mounted) return;
    Map<String, dynamic>? sent;
    final ok = await runAction(context, () async {
      sent = asMap(await api.post('/guardian/mine', {'email': email}));
    });
    if (!ok || sent == null || !context.mounted) return;
    final code = await askCode(
      context,
      'Enter their code',
      '${sent!['message']}',
      devCode: sent!['dev_code'] as String?,
    );
    if (code == null || code.isEmpty || !context.mounted) return;
    final done = await runAction(context, () async {
      final r = asMap(await api.post('/guardian/mine/confirm', {'code': code}));
      appState.setUser(asMap(r['user']));
    }, success: '$email is now your caregiver');
    if (done) reload();
  }

  static Future<void> _remove(BuildContext context, VoidCallback reload, String email) async {
    if (!await confirmDialog(
      context,
      'Remove caregiver?',
      '$email will no longer be able to use MediTrust for you. You can add a caregiver again later.',
      ok: 'Remove',
    )) {
      return;
    }
    if (!context.mounted) return;
    final done = await runAction(context, () async {
      final r = asMap(await api.delete('/guardian/mine'));
      appState.setUser(asMap(r['user']));
    }, success: 'Caregiver removed');
    if (done) reload();
  }
}

class _DependentCard extends StatelessWidget {
  const _DependentCard(this.d);
  final Map<String, dynamic> d;

  @override
  Widget build(BuildContext context) {
    final status = '${d['status']}';
    final waitingForCode = status == 'pending_contact';
    final needsId = d['needs_national_id'] == true;
    return Card(
      child: ListTile(
        leading: Icon(d['account_type'] == 'child' ? Icons.child_care : Icons.elderly, size: 32),
        title: Text('${d['full_name']}${accountTag(d)}'),
        subtitle: Text(
          waitingForCode
              ? '${d['email']}\nWaiting for the activation code we emailed you'
              : needsId
              ? "${d['email']}\nEnter the child's national ID number to finish"
              : '${d['email']}${d['birth_date'] != null ? ' · born ${d['birth_date']}' : ''}',
        ),
        isThreeLine: waitingForCode || needsId,
        trailing: waitingForCode
            ? null
            : FilledButton(
                onPressed: () => runAction(context, () => appState.actFor(d['id'] as int)),
                child: Text(needsId ? 'Enter ID' : 'Act for'),
              ),
      ),
    );
  }
}
