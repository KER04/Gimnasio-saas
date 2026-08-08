import { Component } from '@angular/core';
import { RouterOutlet } from '@angular/router';

import { Dialogo } from './shared/dialogo/dialogo';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, Dialogo],
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App {}
