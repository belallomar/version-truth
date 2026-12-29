import 'package:material_ui/material_ui.dart';

WidgetStateProperty<Color?> selectedColor() {
  return WidgetStateProperty.resolveWith((states) {
    return states.contains(WidgetState.selected) ? Colors.red : null;
  });
}
