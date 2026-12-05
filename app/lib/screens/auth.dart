import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../config.dart';
import '../state.dart';
import '../util.dart';
import '../widgets.dart';

class _AuthFrame extends StatelessWidget {
  const _AuthFrame({required this.title, required this.children, this.subtitle});
  final String title;
  final String? subtitle;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(24),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 460),
            child: Card(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Row(
                      children: [
                        Icon(Icons.health_and_safety, color: Theme.of(context).colorScheme.primary, size: 32),
                        const SizedBox(width: 8),
                        Text('MediTrust AI', style: Theme.of(context).textTheme.titleLarge),
                      ],
                    ),
                    const SizedBox(height: 16),
                    Text(title, style: Theme.of(context).textTheme.headlineSmall),
                    if (subtitle != null) ...[
                      const SizedBox(height: 6),
                      Text(subtitle!, style: const TextStyle(color: Colors.black54)),
                    ],
                    const SizedBox(height: 20),
                    ...children,
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------- login
class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _email = TextEditingController();
  final _password = TextEditingController();
  bool _busy = false;
  bool _hide = true;

  Future<void> _login() async {
    setState(() => _busy = true);
    try {
      await appState.login(_email.text, _password.text);
    } catch (e) {
      if (mounted) showMessage(context, '$e', error: true);
    }
    if (mounted) setState(() => _busy = false);
  }

  @override
  Widget build(BuildContext context) {
    return _AuthFrame(
      title: 'Log in',
      subtitle: 'Patients, physicians and administrators use the same login.',
      children: [
        TextField(
          controller: _email,
          keyboardType: TextInputType.emailAddress,
          decoration: const InputDecoration(labelText: 'Email', prefixIcon: Icon(Icons.email_outlined)),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _password,
          obscureText: _hide,
          onSubmitted: (_) => _login(),
          decoration: InputDecoration(
            labelText: 'Password',
            prefixIcon: const Icon(Icons.lock_outline),
            suffixIcon: IconButton(
              icon: Icon(_hide ? Icons.visibility : Icons.visibility_off),
              onPressed: () => setState(() => _hide = !_hide),
            ),
          ),
        ),
        const SizedBox(height: 20),
        FilledButton(
          onPressed: _busy ? null : _login,
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: _busy
                ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                : const Text('Log in'),
          ),
        ),
        const SizedBox(height: 8),
        TextButton(
          onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => const RegisterScreen())),
          child: const Text('New here? Create an account'),
        ),
        const SizedBox(height: 8),
        Text(
          'Server: $apiBaseUrl',
          textAlign: TextAlign.center,
          style: const TextStyle(fontSize: 11, color: Colors.black45),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------- register
class RegisterScreen extends StatefulWidget {
  const RegisterScreen({super.key});

  @override
  State<RegisterScreen> createState() => _RegisterScreenState();
}

class _RegisterScreenState extends State<RegisterScreen> {
  final _form = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _email = TextEditingController();
  final _phone = TextEditingController();
  final _guardian = TextEditingController();
  final _password = TextEditingController();
  final _confirm = TextEditingController();

  /// adult | child | elder; null until the person chooses.
  String? _type;

  /// An elder may sign up without a caregiver: the code then goes to their own email.
  bool _withCaregiver = true;
  String _role = 'patient';
  String? _specialty;
  List<String> _specialties = [];
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    api
        .get('/meta')
        .then((m) {
          if (!mounted) return;
          setState(() => _specialties = List<String>.from((m as Map)['specialties'] as List));
        })
        .catchError((Object _) {});
  }

  Future<void> _submit() async {
    if (!_form.currentState!.validate()) return;
    if (_role == 'physician' && _specialty == null) {
      showMessage(context, 'Choose your specialty', error: true);
      return;
    }
    final adult = _type == 'adult';
    setState(() => _busy = true);
    try {
      await appState.register({
        'account_type': _type,
        'full_name': _name.text.trim(),
        'email': _email.text.trim(),
        if (adult) 'phone': _phone.text.trim(),
        if (_needsGuardianField) 'guardian_email': _guardian.text.trim(),
        'password': _password.text,
        'role': adult ? _role : 'patient',
        if (adult && _role == 'physician') 'specialty': _specialty,
      });
      if (mounted) Navigator.of(context).pop();
    } catch (e) {
      if (mounted) showMessage(context, '$e', error: true);
    }
    if (mounted) setState(() => _busy = false);
  }

  /// A child always names a guardian; an elder only if they chose to add a caregiver.
  bool get _needsGuardianField => _type == 'child' || (_type == 'elder' && _withCaregiver);

  Future<void> _choose(String type) async {
    if (type != 'elder') {
      setState(() => _type = type);
      return;
    }
    final email = await _askCaregiver();
    if (email == null || !mounted) return; // closed: stay on "Who is this account for?"
    setState(() {
      _type = 'elder';
      _withCaregiver = email.isNotEmpty;
      _guardian.text = email;
    });
  }

  /// "I am an elder": offers to add a caregiver, who gets the activation code by email. Skippable.
  /// Returns the email, '' for "Skip", or null when closed.
  Future<String?> _askCaregiver() {
    final ctrl = TextEditingController(text: _guardian.text);
    final key = GlobalKey<FormState>();
    return showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Add a caregiver?'),
        content: SizedBox(
          width: 420,
          child: Form(
            key: key,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'A caregiver or family member can use MediTrust for you from their own account. We '
                  'email them the code that activates your account, and they give it to you.\n\n'
                  'No caregiver? Skip this: we send the code to your own email, and you can add one later from '
                  'the Family tab.',
                ),
                const SizedBox(height: 12),
                TextFormField(
                  key: const Key('caregiver-email'),
                  controller: ctrl,
                  autofocus: true,
                  keyboardType: TextInputType.emailAddress,
                  decoration: const InputDecoration(labelText: "Caregiver's or family member's email"),
                  validator: (v) => (v ?? '').trim().contains('@') ? null : 'Enter a valid email, or skip',
                ),
              ],
            ),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, ''), child: const Text('Skip')),
          FilledButton(
            onPressed: () {
              if (key.currentState!.validate()) Navigator.pop(ctx, ctrl.text.trim());
            },
            child: const Text('Add caregiver'),
          ),
        ],
      ),
    );
  }

  Widget _typeButton(String type, IconData icon, String title, String detail) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: OutlinedButton(
        style: OutlinedButton.styleFrom(padding: const EdgeInsets.all(14), alignment: Alignment.centerLeft),
        onPressed: () => _choose(type),
        child: Row(
          children: [
            Icon(icon, size: 30),
            const SizedBox(width: 14),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600)),
                  const SizedBox(height: 2),
                  Text(detail, style: const TextStyle(color: Colors.black54)),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _chooseType() {
    return _AuthFrame(
      title: 'Create an account',
      subtitle: 'Who is this account for?',
      children: [
        _typeButton(
          'adult',
          Icons.person,
          'I am an adult (18+)',
          'Email, phone and password, then your Egyptian national ID. Physicians register here.',
        ),
        _typeButton(
          'child',
          Icons.child_care,
          'I am a child',
          'Under 18: your parent or guardian gets a code by email, then enters your national ID number. '
              'They book, message physicians and upload documents for you.',
        ),
        _typeButton(
          'elder',
          Icons.elderly,
          'I am an elder',
          'Optionally name a caregiver or family member: they get the code that activates your account. '
              'Without one, the code comes to you.',
        ),
        TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('I already have an account')),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final type = _type;
    if (type == null) return _chooseType();
    final adult = type == 'adult';
    final word = guardianWord[type] ?? 'guardian';
    return _AuthFrame(
      title: switch (type) {
        'child' => 'Child account',
        'elder' => 'Elder account',
        _ => 'Adult account (18+)',
      },
      subtitle: adult
          ? 'You will confirm a code sent to your email, then verify your national ID.'
          : type == 'child'
          ? 'We will email a code to your $word. Ask them for it; they then enter your national ID '
                'number. No phone is needed.'
          : _withCaregiver
          ? 'We will email a code to your $word. Ask them for it to activate your account. No phone or '
                'national ID is needed.'
          : 'We will email a code to you to activate your account. No phone or national ID is needed. '
                'You can add a caregiver later from the Family tab.',
      children: [
        Form(
          key: _form,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (adult) ...[
                SegmentedButton<String>(
                  segments: const [
                    ButtonSegment(value: 'patient', label: Text('Patient'), icon: Icon(Icons.person)),
                    ButtonSegment(value: 'physician', label: Text('Physician'), icon: Icon(Icons.medical_services)),
                  ],
                  selected: {_role},
                  onSelectionChanged: (s) => setState(() => _role = s.first),
                ),
                const SizedBox(height: 16),
              ],
              TextFormField(
                controller: _name,
                decoration: const InputDecoration(labelText: 'Full name'),
                validator: (v) => (v ?? '').trim().length < 3 ? 'Enter your full name' : null,
              ),
              const SizedBox(height: 12),
              TextFormField(
                controller: _email,
                keyboardType: TextInputType.emailAddress,
                decoration: const InputDecoration(labelText: 'Email'),
                validator: (v) => (v ?? '').contains('@') ? null : 'Enter a valid email',
              ),
              const SizedBox(height: 12),
              if (adult)
                TextFormField(
                  controller: _phone,
                  keyboardType: TextInputType.phone,
                  decoration: const InputDecoration(labelText: 'Phone', hintText: '+20 10 0000 0000'),
                  validator: (v) =>
                      (v ?? '').replaceAll(RegExp(r'[^0-9]'), '').length < 8 ? 'Enter a valid phone' : null,
                )
              else if (!_needsGuardianField)
                Align(
                  alignment: Alignment.centerLeft,
                  child: TextButton.icon(
                    onPressed: () => setState(() => _withCaregiver = true),
                    icon: const Icon(Icons.person_add_alt),
                    label: const Text('Add a caregiver after all'),
                  ),
                )
              else
                TextFormField(
                  controller: _guardian,
                  keyboardType: TextInputType.emailAddress,
                  decoration: InputDecoration(
                    labelText: type == 'child'
                        ? "Parent's or guardian's email"
                        : "Caregiver's or family member's email",
                    helperText: 'The activation code is sent here',
                    suffixIcon: type == 'elder'
                        ? IconButton(
                            tooltip: 'Continue without a caregiver',
                            icon: const Icon(Icons.close),
                            onPressed: () => setState(() {
                              _withCaregiver = false;
                              _guardian.clear();
                            }),
                          )
                        : null,
                  ),
                  validator: (v) {
                    final s = (v ?? '').trim();
                    if (!s.contains('@')) return 'Enter a valid email';
                    if (s.toLowerCase() == _email.text.trim().toLowerCase()) return 'Use a different email from yours';
                    return null;
                  },
                ),
              const SizedBox(height: 12),
              TextFormField(
                controller: _password,
                obscureText: true,
                decoration: const InputDecoration(
                  labelText: 'Password',
                  helperText: 'At least 8 characters, letters and numbers',
                ),
                validator: (v) {
                  final s = v ?? '';
                  if (s.length < 8) return 'At least 8 characters';
                  if (!RegExp(r'[A-Za-z]').hasMatch(s) || !RegExp(r'\d').hasMatch(s)) return 'Use letters and numbers';
                  return null;
                },
              ),
              const SizedBox(height: 12),
              TextFormField(
                controller: _confirm,
                obscureText: true,
                decoration: const InputDecoration(labelText: 'Confirm password'),
                validator: (v) => v == _password.text ? null : 'Passwords do not match',
              ),
              if (adult && _role == 'physician') ...[
                const SizedBox(height: 12),
                InputDecorator(
                  decoration: const InputDecoration(labelText: 'Specialty'),
                  child: DropdownButtonHideUnderline(
                    child: DropdownButton<String>(
                      isExpanded: true,
                      isDense: true,
                      value: _specialty,
                      hint: const Text('Choose'),
                      items: [for (final s in _specialties) DropdownMenuItem(value: s, child: Text(s))],
                      onChanged: (v) => setState(() => _specialty = v),
                    ),
                  ),
                ),
              ],
              const SizedBox(height: 20),
              FilledButton(
                onPressed: _busy ? null : _submit,
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Text(_busy ? 'Creating...' : 'Create account'),
                ),
              ),
              TextButton(
                onPressed: () => setState(() => _type = null),
                child: const Text('Back: choose another account type'),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------- contact code
class VerifyCodeScreen extends StatefulWidget {
  const VerifyCodeScreen({super.key});

  @override
  State<VerifyCodeScreen> createState() => _VerifyCodeScreenState();
}

class _VerifyCodeScreenState extends State<VerifyCodeScreen> {
  final _code = TextEditingController();
  bool _busy = false;

  Future<void> _verify() async {
    setState(() => _busy = true);
    try {
      final r = asMap(await api.post('/auth/verify-code', {'code': _code.text.trim()}));
      appState.setUser(asMap(r['user']));
    } catch (e) {
      if (mounted) showMessage(context, '$e', error: true);
    }
    if (mounted) setState(() => _busy = false);
  }

  Future<void> _resend() async {
    try {
      final r = asMap(await api.post('/auth/resend-code'));
      setState(() => appState.devCode = r['dev_code'] as String?);
      if (mounted) showMessage(context, 'A new code was sent');
    } catch (e) {
      if (mounted) showMessage(context, '$e', error: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    final u = appState.user ?? {};
    final guardian = u['guardian_email'];
    final word = guardianWord[accountTypeOf(u)] ?? 'guardian';
    return _AuthFrame(
      title: guardian != null ? 'Activate your account' : 'Confirm your contact details',
      subtitle: guardian != null
          ? 'We emailed a 6-digit code to your $word at $guardian. Ask them for it and enter it here.'
          : 'Enter the 6-digit code sent to ${u['email']}.',
      children: [
        if (appState.devCode != null)
          InfoBanner(
            'Development mode: no email server is set up, so the code is shown here: '
            '${appState.devCode}',
            icon: Icons.developer_mode,
          ),
        TextField(
          controller: _code,
          keyboardType: TextInputType.number,
          maxLength: 6,
          onSubmitted: (_) => _verify(),
          decoration: const InputDecoration(labelText: 'Verification code'),
        ),
        FilledButton(
          onPressed: _busy ? null : _verify,
          child: const Padding(padding: EdgeInsets.all(12), child: Text('Confirm')),
        ),
        const SizedBox(height: 8),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            TextButton(onPressed: _resend, child: const Text('Send a new code')),
            TextButton(onPressed: () => appState.logout(), child: const Text('Log out')),
          ],
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------- child's national ID number
/// After the guardian's code, a child's account asks for the child's national ID number (from the birth
/// certificate; no card photo). The guardian usually types it.
class ChildIdScreen extends StatefulWidget {
  const ChildIdScreen({super.key});

  @override
  State<ChildIdScreen> createState() => _ChildIdScreenState();
}

class _ChildIdScreenState extends State<ChildIdScreen> {
  final _nid = TextEditingController();
  bool _busy = false;

  Future<void> _submit() async {
    setState(() => _busy = true);
    try {
      final r = asMap(await api.post('/identity/child-national-id', {'national_id': _nid.text.trim()}));
      appState.setUser(asMap(r['user']));
    } catch (e) {
      if (mounted) showMessage(context, '$e', error: true);
    }
    if (mounted) setState(() => _busy = false);
  }

  @override
  Widget build(BuildContext context) {
    final u = appState.user ?? {};
    return _AuthFrame(
      title: "Child's national ID",
      subtitle: appState.acting
          ? "Enter ${u['full_name']}'s 14-digit Egyptian national ID number, as on the birth certificate."
          : "Ask your parent or guardian to enter your 14-digit Egyptian national ID number. It is on your "
                'birth certificate.',
      children: [
        TextField(
          controller: _nid,
          keyboardType: TextInputType.number,
          maxLength: 14,
          onSubmitted: (_) => _submit(),
          decoration: const InputDecoration(labelText: 'National ID number', hintText: '3YYMMDDGGSSSSC'),
        ),
        FilledButton(
          onPressed: _busy ? null : _submit,
          child: const Padding(padding: EdgeInsets.all(12), child: Text('Save')),
        ),
        const SizedBox(height: 8),
        TextButton(
          onPressed: () => appState.acting ? appState.stopActing() : appState.logout(),
          child: Text(appState.acting ? 'Back to my account' : 'Log out'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------- national ID
class IdentityScreen extends StatefulWidget {
  const IdentityScreen({super.key});

  @override
  State<IdentityScreen> createState() => _IdentityScreenState();
}

class _IdentityScreenState extends State<IdentityScreen> {
  final _nid = TextEditingController();
  PickedFile? _file;
  bool _busy = false;
  Map<String, dynamic>? _check;
  bool _loaded = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final r = asMap(await api.get('/identity/status'));
      if (r['user_status'] == 'active') {
        await appState.refresh();
        return;
      }
      if (!mounted) return;
      setState(() {
        _check = r['check'] == null ? null : asMap(r['check']);
        _loaded = true;
      });
    } catch (e) {
      if (mounted) {
        setState(() => _loaded = true);
        showMessage(context, '$e', error: true);
      }
    }
  }

  Future<void> _upload() async {
    if (_nid.text.trim().length != 14) {
      showMessage(context, 'The national ID number has 14 digits', error: true);
      return;
    }
    if (_file == null) {
      showMessage(context, 'Choose a photo or scan of your national ID', error: true);
      return;
    }
    setState(() => _busy = true);
    try {
      await api.upload('/identity/national-id', _file!.bytes, _file!.name, fields: {'national_id': _nid.text.trim()});
      // OCR runs in the background; give it a moment, then check the result.
      await Future<void>.delayed(const Duration(seconds: 2));
      await _load();
    } catch (e) {
      if (mounted) showMessage(context, '$e', error: true);
    }
    if (mounted) setState(() => _busy = false);
  }

  @override
  Widget build(BuildContext context) {
    final status = _check?['status'] as String?;
    final waiting = status == 'processing' || status == 'pending_admin';
    return _AuthFrame(
      title: 'Verify your identity',
      subtitle:
          'Upload a clear photo or scan of your Egyptian national ID. The OCR engine reads the number; '
          'if it is not fully confident, an administrator checks it.',
      children: [
        if (!_loaded) const Center(child: CircularProgressIndicator()),
        if (_loaded && waiting) ..._waiting(status!),
        if (_loaded && !waiting) ...[
          if (status == 'rejected')
            InfoBanner(
              'Your previous upload was rejected: ${_check?['reason'] ?? ''}. Please upload again.',
              icon: Icons.warning_amber,
              color: const Color(0xFFC62828),
            ),
          TextField(
            controller: _nid,
            keyboardType: TextInputType.number,
            maxLength: 14,
            decoration: const InputDecoration(labelText: 'National ID number (14 digits)'),
          ),
          OutlinedButton.icon(
            onPressed: () async {
              final f = await pickDocument();
              if (f != null) setState(() => _file = f);
            },
            icon: const Icon(Icons.upload_file),
            label: Text(_file == null ? 'Choose ID image or PDF' : _file!.name),
          ),
          const SizedBox(height: 16),
          FilledButton(
            onPressed: _busy ? null : _upload,
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Text(_busy ? 'Uploading...' : 'Submit for verification'),
            ),
          ),
        ],
        const SizedBox(height: 8),
        TextButton(onPressed: () => appState.logout(), child: const Text('Log out')),
      ],
    );
  }

  List<Widget> _waiting(String status) {
    final c = _check!;
    final checks = Map<String, dynamic>.from((c['checks'] ?? <String, dynamic>{}) as Map);
    return [
      Row(children: [const Text('Status: '), StatusChip(status)]),
      const SizedBox(height: 12),
      if (status == 'processing') const LinearProgressIndicator(),
      if (status == 'pending_admin')
        const InfoBanner(
          'The automatic check was not fully confident, so an administrator will review your ID. '
          'You can close the app; log in again later.',
        ),
      _kv('Number you entered', '${c['national_id_entered']}'),
      _kv('Number read by OCR', '${c['ocr_number'] ?? 'not found'}'),
      Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: Row(
          children: [
            const Expanded(child: Text('OCR confidence')),
            ConfidenceBar(toDouble(c['confidence'])),
          ],
        ),
      ),
      for (final e in checks.entries)
        if (e.value is bool)
          Row(
            children: [
              Icon(
                e.value == true ? Icons.check_circle : Icons.cancel,
                size: 18,
                color: e.value == true ? const Color(0xFF2E7D32) : const Color(0xFFC62828),
              ),
              const SizedBox(width: 6),
              Text(humanize(e.key)),
            ],
          ),
      const SizedBox(height: 16),
      OutlinedButton.icon(onPressed: _load, icon: const Icon(Icons.refresh), label: const Text('Check status')),
    ];
  }

  Widget _kv(String k, String v) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 4),
    child: Row(
      children: [
        Expanded(child: Text(k)),
        Text(v, style: const TextStyle(fontWeight: FontWeight.w600)),
      ],
    ),
  );
}

class BlockedScreen extends StatelessWidget {
  const BlockedScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return _AuthFrame(
      title: 'Account blocked',
      subtitle: 'Contact the administrator.',
      children: [FilledButton(onPressed: () => appState.logout(), child: const Text('Log out'))],
    );
  }
}
