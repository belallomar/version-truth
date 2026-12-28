import 'package:flutter/material.dart';

WidgetStateProperty<Color?> selectedColor() {
  return WidgetStateProperty.resolveWith((states) {
    return states.contains(WidgetState.selected) ? Colors.red : null;
  });
}
