import 'package:material_ui/material_ui.dart';

import 'screens/admin.dart';
import 'screens/auth.dart';
import 'screens/patient.dart';
import 'screens/physician.dart';
import 'state.dart';
import 'warnings.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  appState.restore();
  runApp(const MeditrustApp());
}

class MeditrustApp extends StatelessWidget {
  const MeditrustApp({super.key, this.checkWarningsEvery = const Duration(seconds: 30)});

  /// How often to ask the server for new warnings (null: only at sign-in; used by tests).
  final Duration? checkWarningsEvery;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'MediTrust AI',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(useMaterial3: true, colorSchemeSeed: const Color(0xFF1F3864)),
      builder: (context, child) => WarningToastHost(checkEvery: checkWarningsEvery, child: child!),
      home: ListenableBuilder(listenable: appState, builder: (context, _) => _route()),
    );
  }

  /// Picks the home screen for the session's status and role (a Factory Method): the rest of the app never
  /// decides which home to show.
  Widget _route() {
    if (appState.loading) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }
    if (!appState.loggedIn) return const LoginScreen();
    switch (appState.status) {
      case 'pending_contact':
        return const VerifyCodeScreen();
      case 'pending_id':
        return appState.accountType == 'child' ? const ChildIdScreen() : const IdentityScreen();
      case 'blocked':
        return const BlockedScreen();
    }
    // Never const here: a const widget is the same instance on every build, so Flutter would skip rebuilding
    // it when the session changes. A guardian who pressed "Act for" would keep seeing their own tabs while
    // the app already used the dependent's session. Keyed by account so each account starts fresh.
    final account = ValueKey('${appState.userId}-${appState.acting}');
    switch (appState.role) {
      case 'patient':
        return PatientHome(key: account);
      case 'physician':
        return PhysicianHome(key: account);
      case 'admin':
        return AdminHome(key: account);
    }
    return const LoginScreen();
  }
}
