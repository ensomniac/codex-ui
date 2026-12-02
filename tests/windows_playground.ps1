# Run on an interactive Windows desktop. The acceptance test owns this window.
param([Parameter(Mandatory)][string]$Title)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$form = New-Object Windows.Forms.Form
$form.Text = $Title
$form.StartPosition = 'Manual'
$form.Location = New-Object Drawing.Point(50, 50)
$form.ClientSize = New-Object Drawing.Size(440, 230)
$form.BackColor = [Drawing.Color]::FromArgb(238, 241, 246)
$field = New-Object Windows.Forms.TextBox
$field.AccessibleName = 'Message'
$field.SetBounds(24, 25, 375, 32)
$activate = New-Object Windows.Forms.Button
$activate.Text = 'Activate demo'
$activate.SetBounds(24, 78, 140, 40)
$result = New-Object Windows.Forms.Label
$result.Text = 'Ready'
$result.SetBounds(24, 150, 390, 45)
$painted = New-Object Windows.Forms.PictureBox
$painted.SetBounds(190, 78, 170, 48)
$painted.AccessibleName = 'Painted control'
$bitmap = New-Object Drawing.Bitmap(170, 48)
$graphics = [Drawing.Graphics]::FromImage($bitmap)
$graphics.Clear([Drawing.Color]::White)
$font = New-Object Drawing.Font('Arial', 20, [Drawing.FontStyle]::Bold)
$graphics.DrawString('Confirm', $font, [Drawing.Brushes]::Black, 5, 5)
$graphics.Dispose()
$font.Dispose()
$painted.Image = $bitmap
$painted.Add_Click({ $result.Text = 'OCR activated' })
$script:count = 0
$activate.Add_Click({ $script:count++; $result.Text = "Activated $script:count - " + $field.Text })
$form.Controls.AddRange(@($field, $activate, $result, $painted))
$form.Add_Shown({ $form.Activate(); $field.Focus() })
[Windows.Forms.Application]::Run($form)
