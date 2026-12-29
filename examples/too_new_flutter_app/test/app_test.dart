import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:too_new_flutter_app/controls.dart';
import 'package:too_new_flutter_app/main.dart';

void main() {
  test('selectedColor returns null for an unselected state', () {
    expect(selectedColor().resolve({}), isNull);
  });

  testWidgets('groupedRadios renders one radio', (tester) async {
    await tester.pumpWidget(
      MaterialApp(home: Scaffold(body: groupedRadios())),
    );
    expect(find.byType(Radio<int>), findsOneWidget);
  });
}
