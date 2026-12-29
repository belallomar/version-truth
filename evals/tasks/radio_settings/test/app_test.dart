import 'package:flutter_test/flutter_test.dart';
import 'package:radio_settings/main.dart';

void main() {
  testWidgets('shows the settings screen', (tester) async {
    await tester.pumpWidget(const MyApp());
    expect(find.text('Settings'), findsOneWidget);
    expect(find.text('Notification settings will go here.'), findsOneWidget);
  });
}
